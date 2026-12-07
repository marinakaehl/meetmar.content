#!/usr/bin/env python3
"""Reaction-/Voice-over-Reel: B-Roll füllt das Bild, Marinas Kopf als Kreis unten rechts.

Aufruf: python3 tools/pipreel.py reels/challenge/handstand.json out/challenge/handstand.mp4

Spec (JSON):
  vo:        Quelle mit Marinas Sprache (Talking Head)
  words:     Wort-Zeitstempel (tools/transcribe.py)
  drop:      Startzeiten von Wörtern, die rausfliegen (Versprecher)
  fix:       {"falsch": "richtig"} für Untertitel
  gap/pad:   Pausen-Schwelle und Rand in Sekunden
  crop:      [x, y, size] Quadrat um das Gesicht in der 720x1280-Quelle
  broll:     [[datei, von, bis], ...] nacheinander, wird auf VO-Länge gekürzt
  hook:      Text oben ab Bild 1, hook_until Sekunden
"""
import json, os, subprocess, sys
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "design", "fonts")
W, H = 1080, 1920
HDR = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
PIP, PX, PY = 400, 1080 - 400 - 44, 1920 - 400 - 330


def ranges(words, gap, pa, pb):
    r = []
    for s, e, *_ in words:
        if r and s - r[-1][1] < gap: r[-1][1] = e
        else: r.append([s, e])
    return [[max(0, a - pa), b + pb] for a, b in r]


def ass_t(t): return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def main():
    spec_path, out = sys.argv[1], sys.argv[2]
    sp = json.load(open(spec_path)); work = os.path.splitext(out)[0] + "_work"; os.makedirs(work, exist_ok=True)
    words = [w for w in json.load(open(os.path.join(ROOT, sp["words"]))) if w[0] not in sp.get("drop", [])]
    rg = ranges(words, sp.get("gap", 0.22), *sp.get("pad", [0.04, 0.08]))
    total = sum(b - a for a, b in rg)
    print(f"VO {total:.2f}s in {len(rg)} Stücken")

    # Wortzeiten -> Ausgabezeit
    def tmap(t):
        acc = 0
        for a, b in rg:
            if a <= t <= b: return acc + t - a
            acc += b - a
        return None
    fix = sp.get("fix", {})
    ow = [(tmap(s), tmap(e), fix.get(t, t)) for s, e, t, *_ in words if tmap(s) is not None]

    # Untertitel: Gruppen bis 3 Wörter oder Satzzeichen
    groups, cur = [], []
    for w in ow:
        cur.append(w)
        if len(cur) == 3 or w[2][-1] in ".,?!": groups.append(cur); cur = []
    if cur: groups.append(cur)
    hook_until = sp.get("hook_until", 3.6)
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             "Style: Cap,Geist SemiBold,84,&H00EAEFF1,&H00EAEFF1,&H000F1010,&H64000000,0,0,0,0,100,100,0,0,1,5,2,5,60,60,0,1",
             "Style: Hook,Geist SemiBold,96,&H000F1010,&H000F1010,&H00EAEFF1,&H00EAEFF1,0,0,0,0,100,100,0,0,3,22,0,8,70,70,230,1",
             "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    hook = "\\N".join(sp["hook"])
    lines.append(f"Dialogue: 2,{ass_t(0)},{ass_t(hook_until)},Hook,,0,0,0,,{hook}")
    for i, g in enumerate(groups):
        st = g[0][0]; en = groups[i + 1][0][0] if i + 1 < len(groups) else total
        en = min(en, g[-1][1] + 0.6)
        if en <= hook_until: continue
        st = max(st, hook_until)
        txt = " ".join(w[2] for w in g).upper()
        lines.append(f"Dialogue: 1,{ass_t(st)},{ass_t(en)},Cap,,0,0,0,,{{\\pos(540,1010)}}{txt}")
    open(f"{work}/cap.ass", "w").write("\n".join(lines) + "\n")

    # Kreis-Maske + Ring
    m = Image.new("L", (PIP, PIP), 0); ImageDraw.Draw(m).ellipse((0, 0, PIP - 1, PIP - 1), fill=255); m.save(f"{work}/mask.png")
    ring = Image.new("RGBA", (PIP + 16, PIP + 16), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((0, 0, PIP + 15, PIP + 15), outline=(241, 239, 234, 255), width=8); ring.save(f"{work}/ring.png")

    # B-Roll-Plan auf VO-Länge
    br, t = [], 0.0
    for f, a, b in sp["broll"]:
        d = min(b - a, total - t)
        if d <= 0.05: break
        br.append((f, a, d)); t += d
    if t < total - 0.05: sys.exit(f"B-Roll zu kurz: {t:.1f}s von {total:.1f}s")

    def ff(args): subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "2"] + args, check=True)
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p"]
    vo = os.path.join(ROOT, sp["vo"]); x, y, s = sp["crop"]
    # 1) Kopf + Ton: Stücke einzeln schneiden, dann zusammensetzen
    lst = open(f"{work}/head.txt", "w")
    for i, (a, b) in enumerate(rg):
        ff(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", vo, "-vf", f"{HDR},crop={s}:{s}:{x}:{y},scale={PIP}:{PIP},fps=30",
            "-af", "aresample=48000"] + enc + ["-c:a", "pcm_s16le", f"{work}/h{i}.mov"])
        lst.write(f"file 'h{i}.mov'\n")
    lst.close()
    ff(["-f", "concat", "-safe", "0", "-i", f"{work}/head.txt", "-c", "copy", f"{work}/head.mov"])
    # 2) B-Roll-Stücke einzeln nach SDR 1080x1920
    lst = open(f"{work}/broll.txt", "w")
    for j, (f, a, d) in enumerate(br):
        ff(["-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", os.path.join(ROOT, f), "-an", "-vf",
            f"{HDR},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,eq=contrast=1.03:saturation=1.03"]
           + enc + [f"{work}/b{j}.mp4"])
        lst.write(f"file 'b{j}.mp4'\n")
    lst.close()
    # 3) Zusammensetzen
    fc = [f"[1:v]format=rgba[hsq]", f"[2:v]format=gray,scale={PIP}:{PIP}[mk]", "[hsq][mk]alphamerge[head]",
          f"[0:v][3:v]overlay={PX - 8}:{PY - 8}[bg2]",
          f"[bg2][head]overlay={PX}:{PY}:shortest=1,subtitles={work}/cap.ass:fontsdir={FONTS},format=yuv420p[v]",
          "[1:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"]
    ff(["-f", "concat", "-safe", "0", "-i", f"{work}/broll.txt", "-i", f"{work}/head.mov",
        "-loop", "1", "-i", f"{work}/mask.png", "-loop", "1", "-i", f"{work}/ring.png",
        "-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out])
    print("fertig:", out, f"{total:.1f}s")


if __name__ == "__main__":
    main()
