import AppKit
import Foundation
import ImageIO
import PDFKit
import Vision

struct OCRResult: Codable {
    let path: String
    let ok: Bool
    let text: String
    let pages: Int
    let lines: Int
    let error: String?
}

func recognizeCGImage(_ cgImage: CGImage, minConfidence: Float = 0.45) throws -> [String] {
    var recognized: [String] = []
    var recognitionError: Error?

    let request = VNRecognizeTextRequest { req, err in
        if let err = err {
            recognitionError = err
            return
        }
        guard let observations = req.results as? [VNRecognizedTextObservation] else { return }
        // Sort observations top-to-bottom (Vision y=0 is bottom), left-to-right within same line band.
        let sorted = observations.sorted { a, b in
            let ay = a.boundingBox.midY
            let by = b.boundingBox.midY
            if abs(ay - by) > 0.015 {
                return ay > by
            }
            return a.boundingBox.minX < b.boundingBox.minX
        }
        for obs in sorted {
            guard let top = obs.topCandidates(1).first else { continue }
            if top.confidence >= minConfidence {
                let s = top.string.trimmingCharacters(in: .whitespacesAndNewlines)
                if !s.isEmpty {
                    recognized.append(s)
                }
            }
        }
    }
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    try handler.perform([request])
    if let err = recognitionError {
        throw err
    }
    return recognized
}

func loadCGImage(at url: URL) -> CGImage? {
    if let src = CGImageSourceCreateWithURL(url as CFURL, nil),
       let img = CGImageSourceCreateImageAtIndex(src, 0, nil) {
        return img
    }
    if let nsImg = NSImage(contentsOf: url) {
        var rect = NSRect(origin: .zero, size: nsImg.size)
        return nsImg.cgImage(forProposedRect: &rect, context: nil, hints: nil)
    }
    return nil
}

func renderPDFPage(_ page: PDFPage, scale: CGFloat = 2.0) -> CGImage? {
    let bounds = page.bounds(for: .mediaBox)
    guard bounds.width > 0 && bounds.height > 0 else { return nil }
    let maxDim: CGFloat = 2400.0
    let rawScale = min(scale, maxDim / max(bounds.width, bounds.height))
    let width = max(1, Int(bounds.width * rawScale))
    let height = max(1, Int(bounds.height * rawScale))
    guard let cs = CGColorSpace(name: CGColorSpace.sRGB),
          let ctx = CGContext(
            data: nil,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: cs,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
          ) else {
        return nil
    }
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
    ctx.scaleBy(x: rawScale, y: rawScale)
    page.draw(with: .mediaBox, to: ctx)
    return ctx.makeImage()
}

func processFile(path: String, maxPDFPages: Int) -> OCRResult {
    let url = URL(fileURLWithPath: path)
    let ext = url.pathExtension.lowercased()

    if ext == "pdf" {
        guard let doc = PDFDocument(url: url) else {
            return OCRResult(path: path, ok: false, text: "", pages: 0, lines: 0, error: "Cannot open PDF")
        }
        let pageCount = doc.pageCount
        let limit = min(pageCount, maxPDFPages)
        var pageTexts: [String] = []
        var totalLines = 0
        for idx in 0..<limit {
            autoreleasepool {
                guard let page = doc.page(at: idx),
                      let cg = renderPDFPage(page) else { return }
                if let lines = try? recognizeCGImage(cg), !lines.isEmpty {
                    totalLines += lines.count
                    pageTexts.append("--- Page \(idx + 1) ---\n" + lines.joined(separator: "\n"))
                }
            }
        }
        if pageCount > limit {
            pageTexts.append("[\(pageCount - limit) additional PDF page(s) skipped after \(limit)-page OCR limit]")
        }
        return OCRResult(
            path: path,
            ok: true,
            text: pageTexts.joined(separator: "\n\n"),
            pages: limit,
            lines: totalLines,
            error: nil
        )
    }

    guard let cg = loadCGImage(at: url) else {
        return OCRResult(path: path, ok: false, text: "", pages: 0, lines: 0, error: "Unsupported or unreadable image")
    }
    do {
        let lines = try recognizeCGImage(cg)
        return OCRResult(
            path: path,
            ok: true,
            text: lines.joined(separator: "\n"),
            pages: 1,
            lines: lines.count,
            error: nil
        )
    } catch {
        return OCRResult(path: path, ok: false, text: "", pages: 0, lines: 0, error: error.localizedDescription)
    }
}

let args = Array(CommandLine.arguments.dropFirst())
var maxPages = 25
var batchStdin = false
var files: [String] = []

var i = 0
while i < args.count {
    let a = args[i]
    if a == "--batch-stdin" {
        batchStdin = true
    } else if a == "--max-pdf-pages", i + 1 < args.count {
        i += 1
        maxPages = Int(args[i]) ?? 25
    } else {
        files.append(a)
    }
    i += 1
}

let encoder = JSONEncoder()
func emit(_ res: OCRResult) {
    if let data = try? encoder.encode(res), let s = String(data: data, encoding: .utf8) {
        print(s)
        fflush(stdout)
    }
}

if batchStdin {
    while let line = readLine() {
        let p = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if p.isEmpty { continue }
        autoreleasepool {
            emit(processFile(path: p, maxPDFPages: maxPages))
        }
    }
} else {
    for f in files {
        autoreleasepool {
            emit(processFile(path: f, maxPDFPages: maxPages))
        }
    }
}
