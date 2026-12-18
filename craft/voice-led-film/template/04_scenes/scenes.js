// The film's picture: one VLF.scene per stretch, each timed from the cue sheet and the words.
VLF.scene("open", { from: 0 }, (root) => {
  const svg = VLF.svgLayer(root);
  const title = VLF.s("text", { x: 960, y: 540, "text-anchor": "middle", "font-size": 120, "font-weight": 800, style: "fill: var(--ink)" }, svg, "Title");
  return (t) => {
    VLF.show(title, t, { at: 0.2, from: { opacity: 0, y: 40 }, ease: "outBack", origin: [960, 540] });
  };
});
