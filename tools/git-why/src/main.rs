//! git-why follows a line's history past the commits where git loses track of it, through the
//! Agent Trace records kept in git notes, and names the app and model behind each commit it passes
//! with what its agent says it was asked and did.
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};
use std::{
    collections::HashSet,
    env,
    fmt::Write as _,
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

/// One Agent Trace record per line, attached to each commit that rewrote lines git can't follow.
const NOTES: &str = "refs/notes/agent-trace";
/// The same records on an ordinary branch, because a Claude cloud session can push only branches.
const NOTES_BRANCH: &str = "refs/heads/agent-trace";
/// Where a sync parks origin's copies of the records while it merges them in.
const REMOTE_NOTES: &str = "refs/notes/agent-trace-remote";
const REMOTE_BRANCH_NOTES: &str = "refs/notes/agent-trace-branch";
/// A `Model:` line and its `Source:` for each commit whose message names no model.
const MODEL_NOTES: &str = "refs/notes/model";
/// The `related` link type naming the line a range was rewritten from.
const DERIVED_FROM: &str = "derived_from";
/// The metadata namespace holding a new link's note.
const NAMESPACE: &str = "git-why";
/// Legacy namespace still present on historical Home Soda Machine notes.
const LEGACY_NAMESPACE: &str = "com.homesodamachine";
/// How many hops a trail may take before it counts as a loop.
const MAX_HOPS: usize = 32;
const NULL_SHA: &str = "0000000000000000000000000000000000000000";

const USAGE: &str = "usage:
  git why <path> <line | /regex/> [--rev REV] [--json]
  git why <path>:<line>
  git why link <commit>:<path>:<line[-end]> <from-commit>:<from-path>:<line[-end]> [--from-repo PATH] [--note TEXT] [--no-push]
  git why link <commit>:<path>:<line[-end]> <github-permalink-url> [--note TEXT] [--no-push]
  git why origin <commit>:<path>:<line[-end]> --note TEXT [--no-push]";

fn main() {
    if let Err(error) = run() {
        eprintln!("git why: {error:#}");
        std::process::exit(1);
    }
}

fn run() -> Result<()> {
    let args: Vec<String> = env::args().skip(1).collect();
    if matches!(args.first().map(String::as_str), None | Some("-h") | Some("--help")) {
        println!("{USAGE}");
        return Ok(());
    }
    let root = git(None, &["rev-parse", "--show-toplevel"])?.trim().to_string();
    match args.first().map(String::as_str) {
        Some("link") => link(&root, &args[1..], true),
        Some("origin") => link(&root, &args[1..], false),
        _ => follow(&root, &args),
    }
}

fn git(root: Option<&str>, args: &[&str]) -> Result<String> {
    let mut command = Command::new("git");
    if let Some(root) = root {
        command.arg("-C").arg(root);
    }
    let out = command.args(args).stdin(Stdio::null()).output().context("running git")?;
    if !out.status.success() {
        bail!("git {}: {}", args.join(" "), String::from_utf8_lossy(&out.stderr).trim());
    }
    Ok(String::from_utf8_lossy(&out.stdout).into_owned())
}

fn git_stdin(root: &str, args: &[&str], input: &str) -> Result<()> {
    let mut child = Command::new("git")
        .arg("-C")
        .arg(root)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .context("running git")?;
    child.stdin.take().context("git stdin")?.write_all(input.as_bytes())?;
    let out = child.wait_with_output()?;
    ensure!(out.status.success(), "git {}: {}", args.join(" "), String::from_utf8_lossy(&out.stderr).trim());
    Ok(())
}

// --- following a line ---

struct Blame {
    commit: String,
    path: String,
    line: u64,
    content: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Permalink {
    repo: Option<String>,
    commit: String,
    path: String,
    start: u64,
    end: u64,
    url: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Target {
    repo: Option<String>,
    commit: String,
    path: String,
    line: u64,
    url: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Link {
    /// The earlier line, or none when the record says the line begins in this commit.
    from: Option<Target>,
    note: Option<String>,
}

struct Hop {
    root: String,
    repo: Option<String>,
    blame: Blame,
    link: Option<Link>,
    unresolved: bool,
}

struct Trace {
    hops: Vec<Hop>,
    message: String,
    unlinked: bool,
}

fn follow(root: &str, args: &[String]) -> Result<()> {
    let (mut rev, mut json_out, mut positional) = (None, false, vec![]);
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--rev" => {
                rev = Some(args.get(i + 1).context("--rev needs a revision")?.clone());
                i += 1;
            }
            "--json" => json_out = true,
            other => positional.push(other.to_string()),
        }
        i += 1;
    }
    let (path, spec) = match positional.as_slice() {
        [path, line] => (path.clone(), line.clone()),
        [one] => match one.rsplit_once(':') {
            Some((path, line)) => (path.to_string(), line.to_string()),
            None => bail!("{USAGE}"),
        },
        _ => bail!("{USAGE}"),
    };
    let path = repo_path(root, &path)?;
    let repos_env = env::var("GIT_WHY_REPOS").ok();
    let home = env::var_os("HOME").map(PathBuf::from);
    let traced = trace(root, &path, &spec, rev, repos_env.as_deref(), home.as_deref())?;
    if json_out {
        println!("{}", format_json(&traced)?);
    } else {
        print!("{}", format_text(&traced)?);
    }
    Ok(())
}

/// Follows a line's provenance through git blame and Agent Trace notes, crossing local checkouts
/// when a `derived_from` GitHub permalink points to another repository.
fn trace(
    root: &str,
    path: &str,
    spec: &str,
    rev: Option<String>,
    repos_env: Option<&str>,
    home: Option<&Path>,
) -> Result<Trace> {
    let range = if spec.starts_with('/') {
        format!("{spec},+1")
    } else {
        format!("{0},{0}", spec.parse::<u64>().context("line number")?)
    };
    let mut cur_root = git(Some(root), &["rev-parse", "--show-toplevel"])?.trim().to_string();
    let mut cur_repo = github_slug(&cur_root);
    let mut fetched = HashSet::new();
    if fetched.insert(cur_root.clone()) {
        prepare(&cur_root);
    }

    let mut path = path.to_string();
    let mut hops: Vec<Hop> = vec![];
    let mut at = (rev, range);
    for _ in 0..MAX_HOPS {
        let blame = blame(&cur_root, at.0.as_deref(), &path, &at.1)?;
        if blame.commit == NULL_SHA {
            hops.push(Hop { root: cur_root.clone(), repo: cur_repo.clone(), blame, link: None, unresolved: false });
            break;
        }
        let link = derived_from(&records(&cur_root, &blame.commit), &blame.commit, &blame.path, blame.line);
        let next = link.as_ref().and_then(|l| l.from.clone());
        match next {
            Some(target) => {
                if is_different_repo(cur_repo.as_deref(), target.repo.as_deref()) {
                    let target_slug = target.repo.as_deref().unwrap_or("");
                    match resolve_repo(&cur_root, target_slug, repos_env, home) {
                        Some(next_root) => {
                            hops.push(Hop { root: cur_root.clone(), repo: cur_repo.clone(), blame, link, unresolved: false });
                            if fetched.insert(next_root.clone()) {
                                prepare(&next_root);
                            }
                            cur_root = next_root;
                            cur_repo = github_slug(&cur_root);
                            path = target.path;
                            at = (Some(target.commit), format!("{0},{0}", target.line));
                        }
                        None => {
                            hops.push(Hop { root: cur_root.clone(), repo: cur_repo.clone(), blame, link, unresolved: true });
                            break;
                        }
                    }
                } else {
                    hops.push(Hop { root: cur_root.clone(), repo: cur_repo.clone(), blame, link, unresolved: false });
                    path = target.path;
                    at = (Some(target.commit), format!("{0},{0}", target.line));
                }
            }
            None => {
                hops.push(Hop { root: cur_root.clone(), repo: cur_repo.clone(), blame, link, unresolved: false });
                break;
            }
        }
    }
    let last = hops.last().context("no blame")?;
    let message = if last.blame.commit == NULL_SHA {
        String::new()
    } else {
        git(Some(&last.root), &["show", "-s", "--format=%B", &last.blame.commit])?
    };
    let ends_recorded = last.link.is_some();
    let unlinked = !ends_recorded
        && last.blame.commit != NULL_SHA
        && !records(&last.root, &last.blame.commit).is_empty();
    Ok(Trace { hops, message, unlinked })
}

/// The path from the repository root, for a path given from the current directory.
fn repo_path(root: &str, given: &str) -> Result<String> {
    if let Ok(full) = fs::canonicalize(given)
        && let Ok(rel) = full.strip_prefix(fs::canonicalize(root)?)
    {
        return Ok(rel.to_string_lossy().into_owned());
    }
    let prefix = git(None, &["rev-parse", "--show-prefix"])?;
    Ok(format!("{}{}", prefix.trim(), given))
}

fn blame(root: &str, rev: Option<&str>, path: &str, range: &str) -> Result<Blame> {
    // -C -C -M: lines moved or copied unchanged from another file count as that file's, so only a
    // rewrite needs a recorded link.
    let mut args = vec!["blame", "--porcelain", "-C", "-C", "-M", "-L", range];
    if let Some(rev) = rev {
        args.push(rev);
    }
    args.extend(["--", path]);
    let out = git(Some(root), &args)?;
    let mut lines = out.lines();
    let head = lines.next().context("empty blame")?;
    let mut fields = head.split_whitespace();
    let commit = fields.next().context("blame commit")?.to_string();
    let line = fields.next().context("blame line")?.parse()?;
    let (mut blamed_path, mut content) = (path.to_string(), String::new());
    for row in lines {
        if let Some(name) = row.strip_prefix("filename ") {
            blamed_path = name.to_string();
        } else if let Some(text) = row.strip_prefix('\t') {
            content = text.to_string();
            break;
        }
    }
    Ok(Blame { commit, path: blamed_path, line, content })
}

/// The Agent Trace records attached to a commit, one JSON object per note line.
fn records(root: &str, commit: &str) -> Vec<Value> {
    git(Some(root), &["notes", "--ref", NOTES, "show", commit])
        .map(|text| text.lines().filter_map(|row| serde_json::from_str(row.trim()).ok()).collect())
        .unwrap_or_default()
}

fn record_note(record: &Value) -> Option<String> {
    let meta = record["metadata"].as_object()?;
    for ns in [NAMESPACE, LEGACY_NAMESPACE] {
        if let Some(s) = meta.get(ns).and_then(|v| v["note"].as_str()) {
            return Some(s.to_string());
        }
    }
    meta.values().find_map(|v| v["note"].as_str().map(str::to_string))
}

/// The line a recorded link says this commit's line was rewritten from.
fn derived_from(records: &[Value], commit: &str, path: &str, line: u64) -> Option<Link> {
    for record in records {
        if record["vcs"]["revision"].as_str() != Some(commit) {
            continue;
        }
        let note = record_note(record);
        for file in record["files"].as_array().into_iter().flatten() {
            if file["path"].as_str() != Some(path) {
                continue;
            }
            for conversation in file["conversations"].as_array().into_iter().flatten() {
                let urls: Vec<&str> = conversation["related"].as_array().into_iter().flatten()
                    .filter(|r| r["type"].as_str() == Some(DERIVED_FROM))
                    .filter_map(|r| r["url"].as_str())
                    .collect();
                for range in conversation["ranges"].as_array().into_iter().flatten() {
                    let (Some(start), Some(end)) = (range["start_line"].as_u64(), range["end_line"].as_u64()) else { continue };
                    if start <= line && line <= end {
                        if let Some(target) = urls.iter().find_map(|url| parse_permalink(url)) {
                            let offset = (line - start).min(target.end - target.start);
                            return Some(Link {
                                from: Some(Target {
                                    repo: target.repo,
                                    commit: target.commit,
                                    path: target.path,
                                    line: target.start + offset,
                                    url: target.url,
                                }),
                                note,
                            });
                        }
                        if conversation["related"].is_null()
                            && note.as_deref().is_some_and(|text| !text.trim().is_empty())
                        {
                            return Some(Link { from: None, note });
                        }
                    }
                }
            }
        }
    }
    None
}

/// Parses a GitHub blob permalink `https://github.com/<owner>/<repo>/blob/<sha>/<path>#L<a>[-L<b>]`.
fn parse_permalink(url: &str) -> Option<Permalink> {
    let url = url.trim();
    let (repo, rest) = if let Some(after_host) = url
        .strip_prefix("https://github.com/")
        .or_else(|| url.strip_prefix("http://github.com/"))
    {
        let (owner, after_owner) = after_host.split_once('/')?;
        let (repo_name, after_repo) = after_owner.split_once('/')?;
        let rest = after_repo.strip_prefix("blob/")?;
        if owner.is_empty() || repo_name.is_empty() {
            return None;
        }
        (Some(format!("{owner}/{repo_name}")), rest)
    } else {
        let (_, rest) = url.split_once("/blob/")?;
        (None, rest)
    };
    let (location, anchor) = rest.rsplit_once("#L")?;
    let (commit, path) = location.split_once('/')?;
    if commit.is_empty() || path.is_empty() || commit.chars().any(char::is_whitespace) {
        return None;
    }
    let (start, end) = match anchor.split_once("-L") {
        Some((a, b)) => (a.parse().ok()?, b.parse().ok()?),
        None => {
            let a = anchor.parse().ok()?;
            (a, a)
        }
    };
    if start < 1 || end < start {
        return None;
    }
    Some(Permalink {
        repo,
        commit: commit.to_string(),
        path: path.to_string(),
        start,
        end,
        url: url.to_string(),
    })
}

fn is_different_repo(current_slug: Option<&str>, target_slug: Option<&str>) -> bool {
    match (current_slug, target_slug) {
        (Some(cur), Some(target)) => !cur.eq_ignore_ascii_case(target),
        (None, Some(_)) => true,
        (_, None) => false,
    }
}

/// Resolves a local git checkout whose `origin` matches `target_slug` (case-insensitively).
fn resolve_repo(
    current_root: &str,
    target_slug: &str,
    repos_env: Option<&str>,
    home: Option<&Path>,
) -> Option<String> {
    let (_, repo_name) = target_slug.split_once('/')?;
    let mut candidates: Vec<PathBuf> = vec![];
    let push_named = |list: &mut Vec<PathBuf>, parent: &Path| {
        list.push(parent.join(repo_name));
        let lower = repo_name.to_ascii_lowercase();
        if lower != repo_name {
            list.push(parent.join(lower));
        }
    };

    if let Some(entries) = repos_env {
        for raw in entries.split(':').filter(|s| !s.is_empty()) {
            let dir = expand_tilde(raw, home);
            candidates.push(dir.clone());
            push_named(&mut candidates, &dir);
        }
    }
    if let Some(parent) = Path::new(current_root).parent() {
        push_named(&mut candidates, parent);
    }
    if let Some(home) = home {
        push_named(&mut candidates, &home.join("Developer"));
    }

    for candidate in candidates {
        if !candidate.is_dir() || !candidate.join(".git").exists() {
            continue;
        }
        let Some(cand_str) = candidate.to_str() else { continue };
        let Ok(top) = git(Some(cand_str), &["rev-parse", "--show-toplevel"]) else { continue };
        let top = top.trim().to_string();
        if github_slug(&top).as_deref().is_some_and(|slug| slug.eq_ignore_ascii_case(target_slug)) {
            return Some(top);
        }
    }
    None
}

fn expand_tilde(path: &str, home: Option<&Path>) -> PathBuf {
    if let Some(home) = home {
        if path == "~" {
            return home.to_path_buf();
        }
        if let Some(rest) = path.strip_prefix("~/") {
            return home.join(rest);
        }
    }
    PathBuf::from(path)
}

/// The app and model behind a commit: its own `Model:` line, else its note on the model ref,
/// else the line its harness added.
fn model(root: &str, commit: &str) -> Option<String> {
    if commit == NULL_SHA {
        return None;
    }
    let format = "--format=%(trailers:key=Model,valueonly,unfold)%x00%(trailers:key=Co-Authored-By,valueonly,unfold)";
    let trailers = git(Some(root), &["show", "-s", format, commit]).ok()?;
    let (own, coauthors) = trailers.split_once('\0')?;
    if let Some(line) = own.lines().map(str::trim).find(|row| !row.is_empty()) {
        return Some(line.to_string());
    }
    if let Ok(note) = git(Some(root), &["notes", "--ref", MODEL_NOTES, "show", commit])
        && let Some(line) = note.lines().find_map(|row| row.strip_prefix("Model:"))
    {
        return Some(line.trim().to_string());
    }
    coauthors.lines().map(str::trim)
        .find(|row| row.ends_with("<noreply@anthropic.com>") || row.ends_with("<noreply@openai.com>"))
        .and_then(|row| row.rsplit_once(" <"))
        .map(|(name, _)| name.to_string())
}

/// What the commit's agent says it was asked and did: its `Experience:` line.
fn experience(root: &str, commit: &str) -> Option<String> {
    if commit == NULL_SHA {
        return None;
    }
    let line = git(Some(root), &["show", "-s", "--format=%(trailers:key=Experience,valueonly,unfold)", commit]).ok()?;
    line.lines().map(str::trim).find(|row| !row.is_empty()).map(str::to_string)
}

fn format_text(trace: &Trace) -> Result<String> {
    let mut out = String::new();
    let multi_repo = trace.hops.first().is_some_and(|first| trace.hops.iter().any(|h| h.root != first.root));
    for hop in &trace.hops {
        if hop.blame.commit == NULL_SHA {
            let _ = writeln!(out, "Not committed yet\n    {}:{}  {}\n", hop.blame.path, hop.blame.line, hop.blame.content.trim());
            continue;
        }
        let summary = git(Some(&hop.root), &["log", "-1", "--format=%h %ad %s", "--date=short", &hop.blame.commit])?;
        if multi_repo && let Some(repo) = &hop.repo {
            let _ = write!(out, "[{repo}] ");
        }
        let _ = writeln!(out, "{}\n    {}:{}  {}", summary.trim_end(), hop.blame.path, hop.blame.line, hop.blame.content.trim());
        if let Some(model) = model(&hop.root, &hop.blame.commit) {
            let _ = writeln!(out, "    Model: {model}");
        }
        if let Some(experience) = experience(&hop.root, &hop.blame.commit) {
            let _ = writeln!(out, "    Experience: {experience}");
        }
        match &hop.link {
            Some(Link { from: Some(target), note }) => {
                let note_suffix = note.as_ref().map(|n| format!(": {n}")).unwrap_or_default();
                if hop.unresolved {
                    let _ = writeln!(out, "    ↳ derived from {}{note_suffix}", target.url);
                    if let Some(repo) = &target.repo {
                        let _ = writeln!(out, "    ({repo} not found locally)");
                    }
                } else if is_different_repo(hop.repo.as_deref(), target.repo.as_deref()) {
                    let short = &target.commit[..target.commit.len().min(10)];
                    let repo_prefix = target.repo.as_deref().map(|r| format!("{r}:")).unwrap_or_default();
                    let _ = writeln!(out, "    ↳ rewritten from {repo_prefix}{}:{} at {short}{note_suffix}", target.path, target.line);
                } else {
                    let short = &target.commit[..target.commit.len().min(10)];
                    let _ = writeln!(out, "    ↳ rewritten from {}:{} at {short}{note_suffix}", target.path, target.line);
                }
            }
            Some(Link { from: None, note }) => {
                let _ = writeln!(out, "    ↳ begins here: {}", note.as_deref().unwrap_or(""));
            }
            None => {}
        }
        let _ = writeln!(out);
    }
    let last = trace.hops.last().context("no hops")?;
    if trace.unlinked {
        let short = &last.blame.commit[..last.blame.commit.len().min(10)];
        let repo_hint = if trace.hops.first().is_some_and(|first| first.root != last.root) {
            last.repo.as_deref().map(|r| format!(" (in {r})")).unwrap_or_default()
        } else {
            String::new()
        };
        let _ = writeln!(out, "{short} rewrote lines git can't follow, and no link records where this one came from.");
        let _ = writeln!(out, "Find it in {short}^ and record it{repo_hint}:\n  git why link {short}:{}:{} <from-commit>:<from-path>:<line>\n", last.blame.path, last.blame.line);
    }
    if !trace.message.is_empty() {
        for row in trace.message.trim_end().lines() {
            let _ = writeln!(out, "    {row}");
        }
    }
    Ok(out)
}

fn format_json(trace: &Trace) -> Result<String> {
    let mut rows = vec![];
    for hop in &trace.hops {
        let summary = if hop.blame.commit == NULL_SHA {
            String::new()
        } else {
            git(Some(&hop.root), &["log", "-1", "--format=%ad%x09%s", "--date=short", &hop.blame.commit])?
        };
        let (date, subject) = summary.trim_end().split_once('\t').unwrap_or(("", ""));
        let derived = hop.link.as_ref().and_then(|l| {
            l.from.as_ref().map(|target| {
                let cross = is_different_repo(hop.repo.as_deref(), target.repo.as_deref());
                let mut obj = serde_json::Map::new();
                if cross {
                    if let Some(repo) = &target.repo {
                        obj.insert("repo".into(), json!(repo));
                    }
                    obj.insert("url".into(), json!(target.url));
                }
                obj.insert("commit".into(), json!(target.commit));
                obj.insert("path".into(), json!(target.path));
                obj.insert("line".into(), json!(target.line));
                obj.insert("note".into(), json!(l.note));
                if hop.unresolved {
                    obj.insert("unresolved".into(), json!(true));
                }
                Value::Object(obj)
            })
        });
        rows.push(json!({
            "repo": hop.repo,
            "commit": hop.blame.commit,
            "date": date,
            "subject": subject,
            "path": hop.blame.path,
            "line": hop.blame.line,
            "content": hop.blame.content,
            "model": model(&hop.root, &hop.blame.commit),
            "experience": experience(&hop.root, &hop.blame.commit),
            "derived_from": derived,
            "begins_here": hop.link.as_ref().filter(|l| l.from.is_none()).map(|l| json!({"note": l.note})),
        }));
    }
    Ok(serde_json::to_string_pretty(&json!({"hops": rows, "message": trace.message, "unlinked_migration": trace.unlinked}))?)
}

/// Runs git without prompting or printing, and says whether it worked.
fn quiet(root: &str, args: &[&str]) -> bool {
    Command::new("git")
        .arg("-C")
        .arg(root)
        .env("GIT_TERMINAL_PROMPT", "0")
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .is_ok_and(|status| status.success())
}

/// Readies a checkout for tracing: whole history, then every link and model note origin holds.
fn prepare(root: &str) {
    complete_history(root);
    if git(Some(root), &["rev-parse", "--verify", "--quiet", MODEL_NOTES]).is_err() {
        quiet(root, &["fetch", "-q", "origin", &format!("{MODEL_NOTES}:{MODEL_NOTES}")]);
    }
    sync_notes(root);
}

/// In a shallow clone, blame credits every older line to the oldest commit present. File contents
/// are left for git to download as a trace needs them.
fn complete_history(root: &str) {
    let shallow = || git(Some(root), &["rev-parse", "--is-shallow-repository"]).is_ok_and(|s| s.trim() == "true");
    if shallow() {
        quiet(root, &["fetch", "-q", "--unshallow", "--filter=blob:none", "origin"]);
        if shallow() {
            eprintln!("git why: this checkout holds only recent history, so an older line is credited to the wrong commit");
        }
    }
}

/// Merges in the links origin holds, from the notes ref and from the branch. Offline, the local
/// links stand.
fn sync_notes(root: &str) {
    for (from, parked) in [(NOTES, REMOTE_NOTES), (NOTES_BRANCH, REMOTE_BRANCH_NOTES)] {
        if !quiet(root, &["fetch", "-q", "--no-tags", "origin", &format!("+{from}:{parked}")]) {
            continue;
        }
        if git(Some(root), &["rev-parse", "--verify", "--quiet", NOTES]).is_err() {
            quiet(root, &["update-ref", NOTES, parked]);
        } else {
            quiet(root, &["notes", "--ref", NOTES, "merge", "-q", "-s", "cat_sort_uniq", parked]);
        }
    }
}

// --- recording a link ---

struct Place {
    commit: String,
    path: String,
    start: u64,
    end: u64,
}

fn validate_place(root: &str, commit: &str, path: &str, start: u64, end: u64) -> Result<Place> {
    ensure!(start >= 1 && end >= start, "bad line range {start}-{end}");
    let commit = git(Some(root), &["rev-parse", "--verify", &format!("{commit}^{{commit}}")])?.trim().to_string();
    let text = git(Some(root), &["show", &format!("{commit}:{path}")]).with_context(|| format!("{path} at {commit}"))?;
    ensure!(end as usize <= text.lines().count(), "{path} at {commit} has {} lines", text.lines().count());
    Ok(Place { commit, path: path.to_string(), start, end })
}

fn place(root: &str, spec: &str) -> Result<Place> {
    let (commit, rest) = spec.split_once(':').context("expected <commit>:<path>:<line[-end]>")?;
    let (path, lines) = rest.rsplit_once(':').context("expected <commit>:<path>:<line[-end]>")?;
    let (start, end) = match lines.split_once('-') {
        Some((a, b)) => (a.parse()?, b.parse()?),
        None => {
            let a = lines.parse()?;
            (a, a)
        }
    };
    validate_place(root, commit, path, start, end)
}

fn format_permalink(base: &str, place: &Place) -> String {
    let end_anchor = if place.end > place.start { format!("-L{}", place.end) } else { String::new() };
    format!("{base}/blob/{}/{}#L{}{end_anchor}", place.commit, place.path, place.start)
}

fn link(root: &str, args: &[String], derived: bool) -> Result<()> {
    let repos_env = env::var("GIT_WHY_REPOS").ok();
    let home = env::var_os("HOME").map(PathBuf::from);
    link_with_repos(root, args, derived, repos_env.as_deref(), home.as_deref())
}

fn link_with_repos(
    root: &str,
    args: &[String],
    derived: bool,
    repos_env: Option<&str>,
    home: Option<&Path>,
) -> Result<()> {
    let (mut note, mut from_repo, mut push, mut positional) = (None, None, true, vec![]);
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--note" => {
                note = Some(args.get(i + 1).context("--note needs text")?.clone());
                i += 1;
            }
            "--from-repo" => {
                ensure!(derived, "--from-repo only applies to `git why link`");
                from_repo = Some(args.get(i + 1).context("--from-repo needs a repository path")?.clone());
                i += 1;
            }
            "--no-push" => push = false,
            other => positional.push(other.to_string()),
        }
        i += 1;
    }
    let (at, url) = match (derived, positional.as_slice()) {
        (true, [at, from]) => {
            let at = place(root, at)?;
            let url = if from.starts_with("https://") || from.starts_with("http://") {
                ensure!(from_repo.is_none(), "--from-repo takes <commit>:<path>:<line[-end]>, not a URL");
                let parsed = parse_permalink(from)
                    .filter(|p| p.repo.is_some())
                    .context("expected GitHub permalink https://github.com/<owner>/<repo>/blob/<sha>/<path>#L<start>[-L<end>]")?;
                let target_slug = parsed.repo.as_deref().unwrap();
                let local_root = if github_slug(root).as_deref().is_some_and(|s| s.eq_ignore_ascii_case(target_slug)) {
                    Some(root.to_string())
                } else {
                    resolve_repo(root, target_slug, repos_env, home)
                };
                if let Some(target_root) = local_root {
                    let validated = validate_place(&target_root, &parsed.commit, &parsed.path, parsed.start, parsed.end)?;
                    format_permalink(&github_base(&target_root)?, &validated)
                } else {
                    parsed.url
                }
            } else {
                let from_root = match &from_repo {
                    Some(path) => git(Some(path), &["rev-parse", "--show-toplevel"])
                        .with_context(|| format!("--from-repo {path}"))?
                        .trim()
                        .to_string(),
                    None => root.to_string(),
                };
                let from = place(&from_root, from)?;
                format_permalink(&github_base(&from_root)?, &from)
            };
            (at, Some(url))
        }
        (false, [at]) => {
            ensure!(note.as_deref().is_some_and(|text| !text.trim().is_empty()),
                    "origin needs --note saying why the line begins here");
            (place(root, at)?, None)
        }
        _ => bail!("{USAGE}"),
    };
    let mut record = json!({
        "version": "0.1.0",
        "id": uuid4()?,
        "timestamp": now_rfc3339(),
        "vcs": {"type": "git", "revision": at.commit},
        "tool": {"name": "git-why", "version": env!("CARGO_PKG_VERSION")},
        "files": [{"path": at.path, "conversations": [{
            "ranges": [{"start_line": at.start, "end_line": at.end}],
        }]}],
    });
    if let Some(url) = &url {
        record["files"][0]["conversations"][0]["related"] = json!([{"type": DERIVED_FROM, "url": url}]);
    }
    if let Some(note) = &note {
        let mut namespace = serde_json::Map::new();
        namespace.insert(NAMESPACE.to_string(), json!({"note": note}));
        record["metadata"] = Value::Object(namespace);
    }
    let mut lines: Vec<String> = git(Some(root), &["notes", "--ref", NOTES, "show", &at.commit])
        .map(|text| text.lines().map(str::to_string).filter(|l| !l.trim().is_empty()).collect())
        .unwrap_or_default();
    lines.push(serde_json::to_string(&record)?);
    git_stdin(root, &["notes", "--ref", NOTES, "add", "-f", "-F", "-", &at.commit], &(lines.join("\n") + "\n"))?;
    let short = &at.commit[..at.commit.len().min(10)];
    match &url {
        Some(url) => println!("linked {short}:{}:{} ← {url}", at.path, at.start),
        None => println!("recorded {short}:{}:{} as beginning there", at.path, at.start),
    }
    if push {
        push_notes(root)?;
    }
    Ok(())
}

/// Pushes the links to the branch every machine can write and, where the remote allows it, to the
/// notes ref, merging in any someone else pushed first.
fn push_notes(root: &str) -> Result<()> {
    for _ in 0..4 {
        sync_notes(root);
        if quiet(root, &["push", "-q", "--no-verify", "origin", &format!("{NOTES}:{NOTES_BRANCH}")]) {
            quiet(root, &["push", "-q", "--no-verify", "origin", NOTES]);
            return Ok(());
        }
    }
    bail!("could not push the links to {NOTES_BRANCH}; they are recorded locally")
}

fn github_slug_from_remote(remote: &str) -> Option<String> {
    let url = remote.trim().trim_end_matches('/').trim_end_matches(".git").trim_end_matches('/');
    let slug = url
        .strip_prefix("git@github.com:")
        .or_else(|| url.strip_prefix("ssh://git@github.com/"))
        .or_else(|| url.strip_prefix("https://github.com/"))
        .or_else(|| url.strip_prefix("http://github.com/"))?;
    let (owner, repo) = slug.split_once('/')?;
    if owner.is_empty() || repo.is_empty() || repo.contains('/') {
        return None;
    }
    Some(format!("{owner}/{repo}"))
}

fn github_slug(root: &str) -> Option<String> {
    let url = git(Some(root), &["remote", "get-url", "origin"]).ok()?;
    github_slug_from_remote(&url)
}

fn github_base(root: &str) -> Result<String> {
    let slug = github_slug(root).context("origin is not on GitHub")?;
    Ok(format!("https://github.com/{slug}"))
}

fn uuid4() -> Result<String> {
    let mut b = [0u8; 16];
    fs::File::open(Path::new("/dev/urandom"))?.read_exact(&mut b)?;
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    let h: Vec<String> = b.iter().map(|x| format!("{x:02x}")).collect();
    Ok(format!("{}-{}-{}-{}-{}", h[0..4].concat(), h[4..6].concat(), h[6..8].concat(), h[8..10].concat(), h[10..16].concat()))
}

fn now_rfc3339() -> String {
    let secs = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
    let (days, rem) = (secs.div_euclid(86_400), secs.rem_euclid(86_400));
    // Civil date from days since 1970-01-01 (Howard Hinnant's algorithm).
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z", rem / 3_600, rem % 3_600 / 60, rem % 60)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    struct TempDir(PathBuf);

    impl TempDir {
        fn new(label: &str) -> Self {
            static SEQ: AtomicU64 = AtomicU64::new(0);
            let n = SEQ.fetch_add(1, Ordering::Relaxed);
            let path = env::temp_dir().join(format!("git-why-test-{label}-{}-{n}", std::process::id()));
            fs::create_dir_all(&path).expect("create temp dir");
            Self(path)
        }

        fn path(&self) -> &Path {
            &self.0
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn init_repo(dir: &Path, origin: &str) -> String {
        fs::create_dir_all(dir).expect("mkdir repo");
        let dir_str = dir.to_str().expect("utf8 path");
        git(None, &["init", "-b", "main", dir_str]).expect("git init");
        git(Some(dir_str), &["config", "user.name", "Test"]).expect("user.name");
        git(Some(dir_str), &["config", "user.email", "test@example.com"]).expect("user.email");
        git(Some(dir_str), &["config", "commit.gpgsign", "false"]).expect("gpgsign");
        git(Some(dir_str), &["config", "core.sshCommand", "false"]).expect("sshCommand");
        git(Some(dir_str), &["config", "http.proxy", "http://127.0.0.1:1"]).expect("http.proxy");
        git(Some(dir_str), &["remote", "add", "origin", origin]).expect("remote add");
        git(Some(dir_str), &["rev-parse", "--show-toplevel"]).expect("toplevel").trim().to_string()
    }

    fn commit_file(root: &str, rel: &str, content: &str, message: &str) -> String {
        let full = Path::new(root).join(rel);
        if let Some(parent) = full.parent() {
            fs::create_dir_all(parent).expect("mkdir parent");
        }
        fs::write(&full, content).expect("write file");
        git(Some(root), &["add", rel]).expect("git add");
        git(Some(root), &["commit", "-m", message]).expect("git commit");
        git(Some(root), &["rev-parse", "HEAD"]).expect("rev-parse HEAD").trim().to_string()
    }

    fn args(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| (*s).to_string()).collect()
    }

    #[test]
    fn reads_generic_and_legacy_namespaces() {
        let rev = "1111111111111111111111111111111111111111";
        let url = "https://github.com/derekbreden/homesodamachine/blob/2222222222222222222222222222222222222222/a.py#L4-L6";
        let legacy = json!({
            "vcs": {"revision": rev},
            "metadata": {"com.homesodamachine": {"note": "ported from python"}},
            "files": [{"path": "a.rs", "conversations": [{
                "ranges": [{"start_line": 10, "end_line": 12}],
                "related": [{"type": "derived_from", "url": url}]
            }]}]
        });
        let got = derived_from(&[legacy], rev, "a.rs", 11).expect("legacy link");
        assert_eq!(got.note.as_deref(), Some("ported from python"));
        assert_eq!(
            got.from,
            Some(Target {
                repo: Some("derekbreden/homesodamachine".into()),
                commit: "2222222222222222222222222222222222222222".into(),
                path: "a.py".into(),
                line: 5,
                url: url.into(),
            })
        );

        let generic = json!({
            "vcs": {"revision": rev},
            "metadata": {"git-why": {"note": "introduced here"}},
            "files": [{"path": "b.md", "conversations": [{
                "ranges": [{"start_line": 1, "end_line": 3}]
            }]}]
        });
        let got = derived_from(&[generic], rev, "b.md", 2).expect("generic origin");
        assert_eq!(got.note.as_deref(), Some("introduced here"));
        assert_eq!(got.from, None);
    }

    #[test]
    fn parses_permalinks_and_compares_repo_slugs() {
        let sha = "abcdef0123456789abcdef0123456789abcdef01";
        let single = format!("https://github.com/derekbreden/homesodamachine/blob/{sha}/rules/a.md#L12");
        assert_eq!(
            parse_permalink(&single),
            Some(Permalink {
                repo: Some("derekbreden/homesodamachine".into()),
                commit: sha.into(),
                path: "rules/a.md".into(),
                start: 12,
                end: 12,
                url: single,
            })
        );

        let nested_blob = format!("https://github.com/org/blob/blob/{sha}/dir/blob/file.rs#L3-L7");
        let parsed = parse_permalink(&nested_blob).expect("repo and path named blob");
        assert_eq!(parsed.repo.as_deref(), Some("org/blob"));
        assert_eq!(parsed.path, "dir/blob/file.rs");
        assert_eq!((parsed.start, parsed.end), (3, 7));

        let non_github = format!("https://example.com/org/repo/blob/{sha}/a.rs#L4");
        let parsed = parse_permalink(&non_github).expect("non-github still parses path/line");
        assert_eq!(parsed.repo, None);
        assert_eq!(parsed.path, "a.rs");

        // Invalid permalinks
        assert!(parse_permalink(&format!("https://github.com/org/repo/blob/{sha}/a.rs#L9-L4")).is_none());
        assert!(parse_permalink(&format!("https://github.com/org/repo/blob/{sha}/a.rs#L0")).is_none());
        assert!(parse_permalink(&format!("https://github.com/org/repo/tree/{sha}/a.rs#L1")).is_none());
        assert!(parse_permalink(&format!("https://github.com/org/repo/blob/{sha}/a.rs")).is_none());
        assert!(parse_permalink("https://github.com/org/repo/blob//a.rs#L1").is_none());

        // Remote URL slug parsing
        assert_eq!(github_slug_from_remote("git@github.com:derekbreden/harness.git").as_deref(), Some("derekbreden/harness"));
        assert_eq!(github_slug_from_remote("ssh://git@github.com/derekbreden/harness.git").as_deref(), Some("derekbreden/harness"));
        assert_eq!(github_slug_from_remote("https://github.com/derekbreden/harness").as_deref(), Some("derekbreden/harness"));
        assert_eq!(github_slug_from_remote("https://gitlab.com/derekbreden/harness.git"), None);

        // Same-repo vs cross-repo comparison
        assert!(!is_different_repo(Some("derekbreden/harness"), Some("DerekBreden/Harness")));
        assert!(is_different_repo(Some("derekbreden/harness"), Some("derekbreden/homesodamachine")));
        assert!(is_different_repo(Some("derekbreden/harness"), Some("other/harness")));
        assert!(is_different_repo(None, Some("derekbreden/homesodamachine")));
        assert!(!is_different_repo(Some("derekbreden/harness"), None));
    }

    #[test]
    fn traces_and_links_across_sibling_repos() {
        let tmp = TempDir::new("sibling");
        let repo_a = init_repo(&tmp.path().join("repo-a"), "git@github.com:derekbreden/repo-a.git");
        let repo_b = init_repo(&tmp.path().join("repo-b"), "https://github.com/derekbreden/repo-b.git");

        let commit_a1 = commit_file(
            &repo_a,
            "orig.md",
            "# Rule\nOriginal wording from repo-a.\n",
            "Add original rule\n\nModel: Claude Code, Opus\nExperience: I was asked to draft the rule, so I added orig.md.\nDerek: \"write the original rule\"\n",
        );
        let commit_a2 = commit_file(
            &repo_a,
            "refined.md",
            "# Rule\nRefined wording inside repo-a.\n",
            "Refine rule inside repo-a\n\nModel: Codex, GPT-5\nExperience: I was asked to tighten the rule, so I rewrote it in refined.md.\n",
        );
        link_with_repos(
            &repo_a,
            &args(&[
                &format!("{commit_a2}:refined.md:2"),
                &format!("{commit_a1}:orig.md:2"),
                "--note",
                "refined in repo-a",
                "--no-push",
            ]),
            true,
            None,
            None,
        )
        .expect("same-repo link in repo-a");

        let commit_b1 = commit_file(
            &repo_b,
            "rules/shared.md",
            "# Shared Rule\nPromoted wording in repo-b.\n",
            "Promote rule to repo-b\n\nModel: Antigravity, Gemini\nExperience: I was asked to promote the rule, so I added rules/shared.md.\n",
        );
        link_with_repos(
            &repo_b,
            &args(&[
                &format!("{commit_b1}:rules/shared.md:2"),
                &format!("{commit_a2}:refined.md:2"),
                "--from-repo",
                &repo_a,
                "--note",
                "promoted from repo-a",
                "--no-push",
            ]),
            true,
            None,
            None,
        )
        .expect("cross-repo link with --from-repo");

        let traced = trace(&repo_b, "rules/shared.md", "2", None, None, None).expect("trace across repos");
        assert_eq!(traced.hops.len(), 3);
        assert!(!traced.unlinked);
        assert_eq!(traced.hops[0].repo.as_deref(), Some("derekbreden/repo-b"));
        assert_eq!(traced.hops[0].blame.commit, commit_b1);
        assert_eq!(traced.hops[1].repo.as_deref(), Some("derekbreden/repo-a"));
        assert_eq!(traced.hops[1].blame.commit, commit_a2);
        assert_eq!(traced.hops[2].repo.as_deref(), Some("derekbreden/repo-a"));
        assert_eq!(traced.hops[2].blame.commit, commit_a1);
        assert!(traced.message.contains("Derek: \"write the original rule\""));

        let text = format_text(&traced).expect("format_text");
        assert!(text.contains("[derekbreden/repo-b]"), "text:\n{text}");
        assert!(text.contains("[derekbreden/repo-a]"), "text:\n{text}");
        assert!(text.contains("rewritten from derekbreden/repo-a:refined.md:2"), "text:\n{text}");
        assert!(text.contains("promoted from repo-a"), "text:\n{text}");
        assert!(text.contains("Derek: \"write the original rule\""), "text:\n{text}");

        let json_str = format_json(&traced).expect("format_json");
        let parsed: Value = serde_json::from_str(&json_str).expect("valid json");
        assert_eq!(parsed["hops"].as_array().unwrap().len(), 3);
        assert_eq!(parsed["hops"][0]["repo"], "derekbreden/repo-b");
        assert_eq!(parsed["hops"][0]["derived_from"]["repo"], "derekbreden/repo-a");
        assert_eq!(
            parsed["hops"][0]["derived_from"]["url"],
            format!("https://github.com/derekbreden/repo-a/blob/{commit_a2}/refined.md#L2")
        );
        assert_eq!(parsed["hops"][1]["repo"], "derekbreden/repo-a");
        assert!(parsed["hops"][1]["derived_from"]["repo"].is_null());
        assert_eq!(parsed["hops"][2]["repo"], "derekbreden/repo-a");
        assert_eq!(parsed["hops"][2]["commit"], commit_a1);
        assert!(parsed["message"].as_str().unwrap().contains("Derek: \"write the original rule\""));
    }

    #[test]
    fn resolves_via_git_why_repos_developer_home_and_direct_url() {
        let tmp = TempDir::new("env-and-url");
        let custom_dir = tmp.path().join("elsewhere").join("custom-checkout");
        let upstream = init_repo(&custom_dir, "git@github.com:DerekBreden/Upstream-Repo.git");
        let downstream_dir = tmp.path().join("workspace").join("downstream");
        let downstream = init_repo(&downstream_dir, "git@github.com:derekbreden/downstream.git");
        // Non-GitHub decoy sibling with matching folder name must be skipped.
        let _decoy = init_repo(&tmp.path().join("workspace").join("upstream-repo"), "https://gitlab.com/derekbreden/upstream-repo.git");

        let commit_up = commit_file(&upstream, "doc.md", "line one\nline two\n", "Upstream origin\n");
        let commit_down = commit_file(&downstream, "copy.md", "copied one\ncopied two\n", "Downstream copy\n");

        let repos_env = custom_dir.to_str().unwrap();

        // Invalid line in resolvable local repo fails validation.
        let bad_url = format!("https://github.com/derekbreden/upstream-repo/blob/{commit_up}/doc.md#L99");
        assert!(
            link_with_repos(
                &downstream,
                &args(&[&format!("{commit_down}:copy.md:1"), &bad_url, "--no-push"]),
                true,
                Some(repos_env),
                None,
            )
            .is_err()
        );

        // Valid GitHub permalink URL links and validates against the resolved local checkout.
        let good_url = format!("https://github.com/derekbreden/upstream-repo/blob/{commit_up}/doc.md#L2");
        link_with_repos(
            &downstream,
            &args(&[&format!("{commit_down}:copy.md:2"), &good_url, "--note", "from upstream", "--no-push"]),
            true,
            Some(repos_env),
            None,
        )
        .expect("direct permalink link");

        // Trace resolves via GIT_WHY_REPOS (colon-separated, case-insensitive) and skips non-GitHub decoy sibling.
        let colon_repos = format!("/nonexistent/path:{repos_env}");
        let traced = trace(&downstream, "copy.md", "2", None, Some(&colon_repos), None).expect("trace via GIT_WHY_REPOS");
        assert_eq!(traced.hops.len(), 2);
        assert_eq!(traced.hops[1].blame.commit, commit_up);
        assert_eq!(traced.hops[1].repo.as_deref(), Some("DerekBreden/Upstream-Repo"));

        // GIT_WHY_REPOS also resolves when an entry is a parent directory containing `<repo>`.
        let parent_dir = tmp.path().join("bag");
        let named_repo = init_repo(&parent_dir.join("parent-found"), "https://github.com/derekbreden/parent-found.git");
        let resolved = resolve_repo(&downstream, "derekbreden/parent-found", parent_dir.to_str(), None);
        assert_eq!(resolved.as_deref(), Some(named_repo.as_str()));

        // Also check ~/Developer/<repo> resolution fallback.
        let fake_home = tmp.path().join("fake-home");
        let dev_repo = init_repo(&fake_home.join("Developer").join("home-repo"), "https://github.com/derekbreden/home-repo.git");
        let resolved = resolve_repo(&downstream, "derekbreden/home-repo", None, Some(&fake_home));
        assert_eq!(resolved.as_deref(), Some(dev_repo.as_str()));
    }

    #[test]
    fn unresolved_cross_repo_link_stops_cleanly() {
        let tmp = TempDir::new("unresolved");
        let local = init_repo(&tmp.path().join("local-repo"), "git@github.com:derekbreden/local-repo.git");
        let commit = commit_file(&local, "imported.rs", "fn a() {}\nfn b() {}\n", "Import helper\n");

        // Malformed URL is rejected.
        assert!(
            link_with_repos(
                &local,
                &args(&[&format!("{commit}:imported.rs:1"), "https://gitlab.com/org/repo/blob/deadbeef/a.rs#L1", "--no-push"]),
                true,
                None,
                None,
            )
            .is_err()
        );

        let remote_url = "https://github.com/uncloned-org/missing-repo/blob/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/src/lib.rs#L10-L12";
        link_with_repos(
            &local,
            &args(&[&format!("{commit}:imported.rs:1-2"), remote_url, "--note", "copied from upstream", "--no-push"]),
            true,
            None,
            None,
        )
        .expect("record uncloned remote url directly");

        let traced = trace(&local, "imported.rs", "2", None, None, None).expect("unresolved cross-repo does not error");
        assert_eq!(traced.hops.len(), 1);
        assert!(traced.hops[0].unresolved);
        assert!(!traced.unlinked);

        let text = format_text(&traced).expect("format_text");
        assert!(text.contains(&format!("derived from {remote_url}: copied from upstream")), "text:\n{text}");
        assert!(!text.contains("no link records where this one came from"), "text:\n{text}");

        let json_str = format_json(&traced).expect("format_json");
        let parsed: Value = serde_json::from_str(&json_str).expect("valid json");
        assert_eq!(parsed["hops"][0]["repo"], "derekbreden/local-repo");
        assert_eq!(parsed["hops"][0]["derived_from"]["repo"], "uncloned-org/missing-repo");
        assert_eq!(parsed["hops"][0]["derived_from"]["url"], remote_url);
        assert_eq!(parsed["hops"][0]["derived_from"]["line"], 11);
        assert_eq!(parsed["hops"][0]["derived_from"]["unresolved"], true);
        assert_eq!(parsed["unlinked_migration"], false);
    }

    /// Clones `origin` over a real transport, so `--depth` and pushes behave as they do on GitHub.
    fn clone(origin: &Path, dir: &Path, extra: &[&str]) -> String {
        let url = format!("file://{}", origin.display());
        let dir = dir.to_str().expect("utf8 path");
        let mut all = vec!["clone", "-q"];
        all.extend_from_slice(extra);
        all.extend_from_slice(&[&url, dir]);
        git(None, &all).expect("clone");
        git(Some(dir), &["config", "user.name", "Test"]).expect("user.name");
        git(Some(dir), &["config", "user.email", "test@example.com"]).expect("user.email");
        git(Some(dir), &["rev-parse", "--show-toplevel"]).expect("toplevel").trim().to_string()
    }

    fn begins_with(root: &str, line: &str) -> Option<String> {
        let traced = trace(root, "a.txt", line, None, None, None).expect("trace");
        traced.hops.last().and_then(|hop| hop.link.as_ref()).and_then(|link| link.note.clone())
    }

    #[test]
    fn links_travel_both_ways_when_one_side_can_push_only_branches() {
        let tmp = TempDir::new("branch-links");
        let seed = init_repo(&tmp.path().join("seed"), "git@github.com:derekbreden/seed.git");
        let first = commit_file(&seed, "a.txt", "one\n", "First\n\nDerek: \"write one\"\n");
        let second = commit_file(&seed, "a.txt", "one\ntwo\n", "Second\n");
        let origin = tmp.path().join("origin.git");
        git(None, &["clone", "-q", "--bare", &seed, origin.to_str().expect("utf8")]).expect("bare origin");
        git(origin.to_str(), &["config", "uploadpack.allowFilter", "true"]).expect("allowFilter");

        let mac = clone(&origin, &tmp.path().join("mac"), &[]);
        link_with_repos(&mac, &args(&[&format!("{first}:a.txt:1"), "--note", "from the mac"]), false, None, None)
            .expect("mac link");

        // From here on origin takes branches and nothing else, as a cloud session finds it.
        let hook = origin.join("hooks/update");
        fs::write(&hook, "#!/bin/sh\ncase $1 in refs/heads/*) exit 0;; *) exit 1;; esac\n").expect("hook");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&hook, fs::Permissions::from_mode(0o755)).expect("chmod");
        }
        let cloud = clone(&origin, &tmp.path().join("cloud"), &["--depth", "1"]);
        assert_eq!(begins_with(&cloud, "1").as_deref(), Some("from the mac"));
        link_with_repos(&cloud, &args(&[&format!("{second}:a.txt:2"), "--note", "from the cloud"]), false, None, None)
            .expect("cloud link");

        assert_eq!(begins_with(&mac, "2").as_deref(), Some("from the cloud"));
        assert_eq!(begins_with(&mac, "1").as_deref(), Some("from the mac"));
    }
}
