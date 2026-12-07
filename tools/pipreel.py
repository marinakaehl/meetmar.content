#!/usr/bin/env python3
"""Reaction-/Voice-over-Reel: B-Roll füllt das Bild, Marina freigestellt (MODNet) unten rechts.

Aufruf: python3 tools/pipreel.py reels/challenge/handstand.json out/challenge/handstand.mp4

Spec (JSON):
  vo:        Quelle mit Marinas Sprache (Talking Head)
  words:     Wort-Zeitstempel (tools/transcribe.py)
  drop:      Startzeiten von Wörtern, die rausfliegen (Versprecher)
  fix:       {"falsch": "richtig"} für Untertitel
  gap/pad:   Pausen-Schwelle und Rand in Sekunden
  body:      [y0, scale, x] Ausschnitt ab y0 der 720x1280-Quelle, Skalierung, x-Position im Bild (unten bündig)
  broll:     [[datei, von, bis], ...] nacheinander, wird auf VO-Länge gekürzt
  hook:      {"small": Mono-Zeile, "big": [Zeilen]} im MAR-Stil (reel.py render_hook), hook_until Sekunden
"""
import json, os, subprocess, sys
import numpy as np
from PIL import Image, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "design", "fonts")
W, H = 1080, 1920
HDR = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
SRC_W, SRC_H = 720, 1280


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
             "Style: Cap,Geist SemiBold,92,&H00EAEFF1,&H00EAEFF1,&H000F1010,&H000F1010,0,0,0,0,100,100,-1,0,1,0,0,5,40,40,0,1",
             "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for i, g in enumerate(groups):
        st = g[0][0]; en = groups[i + 1][0][0] if i + 1 < len(groups) else total
        en = min(en, g[-1][1] + 0.6)
        if en <= hook_until: continue
        st = max(st, hook_until)
        txt = " ".join(w[2] for w in g).upper()
        pos = "{\\pos(540,1010)"
        lines.append(f"Dialogue: 0,{ass_t(st)},{ass_t(en)},Cap,,0,0,0,,{pos}\\1a&HFF&\\3a&H60&\\bord14\\blur18}}{txt}")
        lines.append(f"Dialogue: 1,{ass_t(st)},{ass_t(en)},Cap,,0,0,0,,{pos}}}{txt}")
    open(f"{work}/cap.ass", "w").write("\n".join(lines) + "\n")

    # Hook im MAR-Stil (wie reel.py): Mono-Zeile + Geist Light, heller Schleier
    sys.path.insert(0, os.path.join(ROOT, "tools")); import reel
    hook = reel.render_hook({"instant": True, "small": sp["hook"].get("small", ""), "big": sp["hook"]["big"],
                      "max_size": sp["hook"].get("max_size", 110), "y": sp["hook"].get("y", 250)}, 1.0)
    hk = hook.copy(); hk.alpha_composite(hook); hk.save(f"{work}/hook.png")  # doppelter Schleier: lesbar auf unruhigem B-Roll

    # B-Roll-Plan auf VO-Länge
    br, t = [], 0.0
    for f, a, b in sp["broll"]:
        d = min(b - a, total - t)
        if d <= 0.05: break
        br.append((f, a, d)); t += d
    if t < total - 0.05: sys.exit(f"B-Roll zu kurz: {t:.1f}s von {total:.1f}s")

    def ff(args): subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "2"] + args, check=True)
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p"]
    vo = os.path.join(ROOT, sp["vo"]); y0, sc, bx = sp.get("body", [300, 0.86, 470])
    bw, bh = int(SRC_W * sc) // 2 * 2, int((SRC_H - y0) * sc) // 2 * 2; by = H - bh
    # 1) Kopf + Ton: Stücke einzeln schneiden, dann zusammensetzen
    lst = open(f"{work}/head.txt", "w")
    for i, (a, b) in enumerate(rg):
        ff(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", vo, "-vf", f"{HDR},crop={SRC_W}:{SRC_H - y0}:0:{y0},scale={bw}:{bh},fps=30,eq=contrast=1.03:saturation=1.03",
            "-af", "aresample=48000"] + enc + ["-c:a", "pcm_s16le", f"{work}/h{i}.mov"])
        lst.write(f"file 'h{i}.mov'\n")
    lst.close()
    ff(["-f", "concat", "-safe", "0", "-i", f"{work}/head.txt", "-c", "copy", f"{work}/head.mov"])
    # 1b) Freistellen: MODNet pro Bild auf der vollen Quelle -> Graustufen-Maske
    if not os.path.exists(f"{work}/mask.mp4"):
        matte = reel.Matte(); n = bw * bh * 3
        dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", f"{work}/head.mov", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
        encm = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-threads", "2", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{bw}x{bh}",
                                 "-r", "30", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "8", "-pix_fmt", "yuv420p",
                                 f"{work}/mask.mp4"], stdin=subprocess.PIPE)
        prev = None; k = 0
        while True:
            buf = dec.stdout.read(n)
            if len(buf) < n: break
            fr = np.frombuffer(buf, np.uint8).reshape(bh, bw, 3)
            a = matte(fr)
            if prev is not None: a = 0.6 * a + 0.4 * prev  # ruhigere Kanten
            prev = a
            m = Image.fromarray((a.clip(0, 1) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.2))
            m = np.asarray(m, np.float32); m[-2:] = m[-3]  # unten bündig
            encm.stdin.write(m.clip(0, 255).astype(np.uint8).tobytes()); k += 1
            if k % 150 == 0: print("matte", k, flush=True)
        encm.stdin.close(); encm.wait(); dec.wait()
    # 2) B-Roll-Stücke einzeln nach SDR 1080x1920
    lst = open(f"{work}/broll.txt", "w")
    for j, (f, a, d) in enumerate(br):
        ff(["-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", os.path.join(ROOT, f), "-an", "-vf",
            f"{HDR},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,eq=contrast=1.03:saturation=1.03"]
           + enc + [f"{work}/b{j}.mp4"])
        lst.write(f"file 'b{j}.mp4'\n")
    lst.close()
    # 3) Zusammensetzen
    # Vorverstärkung: leise Aufnahmen (z. B. Mikro weit weg) erst auf ca. -6 dB Spitze heben, sonst schafft loudnorm es nicht
    vd = subprocess.run(["ffmpeg", "-hide_banner", "-i", f"{work}/head.mov", "-af", "volumedetect", "-f", "null", "-"],
                        capture_output=True, text=True).stderr
    peak = float(vd.split("max_volume:")[1].split("dB")[0]); gain = max(0.0, -6.0 - peak)
    print(f"Ton: Spitze {peak:.1f} dB, Vorverstärkung +{gain:.1f} dB")
    # weicher Schatten hinter der Figur, damit sie sich vom B-Roll löst
    fc = ["[1:v]format=rgba[hc]", "[2:v]format=gray,split[mk][mk2]", "[hc][mk]alphamerge[body]",
          "[mk2]boxblur=18:2,lutyuv=y=val*0.55[sh]",
          f"color=c=black:s={bw}x{bh}:r=30,format=rgba[blk]", "[blk][sh]alphamerge[shadow]",
          f"[0:v][shadow]overlay={bx - 14}:{by + 6}:shortest=1[b1]",
          f"[b1][body]overlay={bx}:{by}:shortest=1[b2]",
          f"[b2][3:v]overlay=0:0:enable='lt(t,{hook_until})'[b3]",
          f"[b3]subtitles={work}/cap.ass:fontsdir={FONTS},format=yuv420p[v]",
          f"[1:a]volume={gain:.1f}dB,highpass=f=80,afftdn=nf=-30,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"]
    ff(["-f", "concat", "-safe", "0", "-i", f"{work}/broll.txt", "-i", f"{work}/head.mov",
        "-i", f"{work}/mask.mp4", "-loop", "1", "-i", f"{work}/hook.png",
        "-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out])
    print("fertig:", out, f"{total:.1f}s")


if __name__ == "__main__":
    main()
