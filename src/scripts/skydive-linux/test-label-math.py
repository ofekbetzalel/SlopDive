"""LaTeX in response labels: detection, rendering and the fallback to text.

The rendering part paints real GTK labels on a private Xvfb display. Pass a
directory to keep the screenshots, and set SKYDIVE_LABEL_NODE to check another
Node, for example the one from the pinned package.
"""
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
math = runpy.run_path(str(HERE / "label-math.py"))

LABELS = {
    "hebrew": r"לפי איינשטיין \(E=mc^2\), והאנרגיה הקינטית היא \(\frac{1}{2}mv^2\).",
    "display": r"משוואת שרדינגר: \[i\hbar\frac{\partial}{\partial t}\Psi=\left(-\frac{\hbar^2}{2m}\nabla^2+V\right)\Psi\] וזהו הפתרון.",
    "matrix": r"Rotation by $\theta$: $$R=\begin{pmatrix}\cos\theta&-\sin\theta\\\sin\theta&\cos\theta\end{pmatrix}$$",
    "bare": r"The kinetic energy is E = \frac{p^2}{2m} here, and \nosuch{x} = v stays as it is.",
    "text": r"\[f(x)=\begin{cases}1&\text{אם } x>0\\0&\text{otherwise}\end{cases}\]",
    "hebrew-inside": r"\[v_{אור}=c,\quad\text{עבור 3 חלקיקים או יותר: } N\ge 3\]",
    "wrap": r"A longer note wraps around \(\sqrt{x^2+y^2}\) and \(\sum_{n=1}^{\infty}\frac{1}{n^2}=\frac{\pi^2}{6}\) without cutting (\(\alpha\)).",
}


def detection():
    def found(text):
        parts = math["split"](text)
        assert "".join(source for _, source, _ in parts) == text, parts
        return [(kind, tex) for kind, _, tex in parts if kind != "text"]

    for text, expected in {
        r"so \(E=mc^2\), ok": [("inline", "E=mc^2")],
        r"with $x^2$.": [("inline", "x^2")],
        r"$$\int_0^1 x\,dx$$": [("display", r"\int_0^1 x\,dx")],
        r"\[a\] and \[b\]": [("display", "a"), ("display", "b")],
        r"E = \frac{1}{2}mv^2": [("display", r"E = \frac{1}{2}mv^2")],
        r"The energy is E = \frac{1}{2} m v^2 here.": [("inline", r"E = \frac{1}{2} m v^2")],
        r"האנרגיה: \hbar \omega, ולכן": [("inline", r"\hbar \omega")],
        r"where \hbar is a constant": [("inline", r"\hbar")],
        r"\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix} is a matrix":
            [("inline", r"\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}")],
        r"\begin{align} a &= b \\ c &= d \end{align}": [("display", r"\begin{align} a &= b \\ c &= d \end{align}")],
    }.items():
        assert found(text) == expected, (text, found(text))
    # Ordinary text with the same characters must never change.
    for text in ("costs $5 and $10", "$5-$10 or $5/$6", "set $HOME/$USER and $PATH", r"C:\Users\frac\name",
                 r"C:\pi\alpha", r"\\server\beta", r"regex \d+\w and \n", r"use `$x$` or `\frac{1}{2}`",
                 r"Price \$5 or \$6", "a \\( b", r"path/\alpha.txt", "x < 3 and y > 2"):
        assert found(text) == [], (text, found(text))
    print("PASS formulas are found without touching prices, paths, code or prose")


def failures():
    """A missing, broken or stuck worker leaves the source text."""
    renderer = math["Renderer"]("/nonexistent/node")
    assert renderer.formula("x", False) == {} and renderer.starts == 0
    with tempfile.TemporaryDirectory() as directory:
        for body in ("exit 0", "exec sleep 30", "echo broken; exec sleep 30"):
            fake = Path(directory) / "node"
            fake.write_text("#!/bin/sh\n" + body + "\n")
            fake.chmod(0o700)
            renderer = math["Renderer"](fake)
            assert renderer.formula("x", False) == {} and renderer.child is None
    print("PASS a failed or stuck renderer is retired")


def pixels(window):
    from gi.repository import Gdk
    width, height = window.get_size()
    return Gdk.pixbuf_get_from_window(window.get_window(), 0, 0, width, height)


def rendering(node, output):
    if not re.fullmatch(r":[0-9]+", os.environ.get("DISPLAY", "")) or not (
        os.environ.get("XAUTHORITY", "").startswith(os.environ["HOME"] + "/xvfb-run.")
    ):
        raise RuntimeError("Private Xvfb session required")
    import time
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk
    scale = int(os.environ["GDK_SCALE"])

    def settle():
        end = time.monotonic() + .15
        while time.monotonic() < end:
            GLib.MainContext.default().iteration(False)

    overlay_type = runpy.run_path(str(HERE / "guest-desktop.py"))["Overlay"]
    overlay = overlay_type.__new__(overlay_type)
    overlay.geometry = overlay.workarea = SimpleNamespace(x=0, y=0, width=1600, height=900)
    overlay.build(Gtk, Gdk, lambda *_, **__: None)
    overlay.math = math["LabelMath"](overlay.gdk, overlay.pixbuf, 900, node)

    def draw(text, name="note"):
        begin = time.monotonic()
        assert overlay.draw({"type": "computer.label", "drawing_id": name, "at": [40, 90], "text": text}) == "displayed"
        took = time.monotonic() - begin
        settle()
        window, label = overlay.labels[name]
        return window, label, took

    try:
        for name, text in LABELS.items():
            window, label, took = draw(text)
            count = {"display": 1, "text": 1, "bare": 1, "hebrew-inside": 1, "wrap": 3}.get(name, 2)
            assert len(label.formulas) == count, (name, len(label.formulas))
            assert label.get_accessible().get_name() == text
            picture = pixels(window)
            assert picture.get_width() == window.get_size()[0] * scale
            if output:
                picture.savev(str(output / f"{name}-{scale}x.png"), "png", [], [])
            print(f"PASS {name} label with {count} formulas in {took*1000:.0f} ms", file=sys.stderr)

        # The formula itself reaches the screen, in the space kept for it.
        window, label, _ = draw(r"\[\rule{3em}{2em}\]")
        (_, width, _, height, _), = label.formulas.values()
        shot = pixels(window)
        data, stride, channels = shot.get_pixels(), shot.get_rowstride(), shot.get_n_channels()
        white = sum(data[y*stride + x*channels] > 230 for y in range(shot.get_height()) for x in range(shot.get_width()))
        assert white > .9 * width * height * scale * scale, (white, width, height)

        for text in (r"Broken \(\frac{\) stays", r"Unknown \(\nosuchcommand x\) stays",
                     r"Loop \(\def\a{\a\a}\a\) stays", r"No link \(\href{https://example.invalid}{x}\) stays",
                     r"Too wide \(" + "x+" * 400 + r"x\) stays", r"Empty $$ $$ stays", "Plain text"):
            _, label, _ = draw(text)
            assert label.get_text() == text and not label.formulas, text
        _, label, _ = draw(r"One: \[a\]\[b\] and \[c\].")
        assert label.get_text() == "One: \n\ufffc\n\ufffc\nand \n\ufffc\u2060.", ascii(label.get_text())
        _, label, _ = draw(r"6 \div 2 = 3 and \(6\div2\), \(\dv{x}{t}\)")
        assert len(label.formulas) == 2
        child = overlay.math.renderer.child
        assert child.poll() is None and overlay.math.renderer.starts == 1
    finally:
        overlay.close()
    assert child.returncode is not None
    print("PASS unsupported TeX stays readable and the renderer ends with the overlay", file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--private"]:
        rendering(sys.argv[2], Path(sys.argv[3]) if sys.argv[3:] else None)
    else:
        detection()
        failures()
        node = os.environ.get("SKYDIVE_LABEL_NODE") or shutil.which("node")
        for scale in (1, 2):
            with tempfile.TemporaryDirectory() as home:
                subprocess.run(
                    ["/usr/bin/xvfb-run", "-a", "-s", f"-screen 0 {1600*scale}x{900*scale}x24 -nolisten tcp",
                     "/usr/bin/python3", "-IB", __file__, "--private", os.path.realpath(node), *sys.argv[1:2]],
                    check=True, timeout=60,
                    env=dict(HOME=home, TMPDIR=home, PATH="/usr/bin:/bin", LANG="C.UTF-8", NO_AT_BRIDGE="1",
                             GSETTINGS_BACKEND="memory", GDK_BACKEND="x11", GDK_SCALE=str(scale),
                             GDK_DPI_SCALE=str(1 / scale)))
