"""Draw LaTeX in a response label as equations, inline with its text.

The label stays an ordinary wrapping Gtk.Label. Each formula becomes one
U+FFFC with a Pango shape of its size, painted after the text is drawn.
Whatever cannot be rendered stays in the label exactly as it was written.
"""
import json
import math
from pathlib import Path
import re
import select
import subprocess
import time

HERE = Path(__file__).resolve().parent
EM = 17  # Matches the x-height of the 15px label font.
COLOR = "#f7f7fa"
OBJECT = "\ufffc"
JOIN = "\u2060"
MAX_FORMULAS, MAX_LENGTH = 24, 2000

# Code in backticks keeps its dollars and backslashes. A single dollar follows
# Pandoc's rule, so prices and shell variables are not taken for a formula.
DELIMITED = re.compile(
    r"(?P<code>`[^`]*`|\\\$)"
    r"|\$\$(?P<d1>.+?)\$\$|\\\[(?P<d2>.+?)\\\]|\\\((?P<i1>.+?)\\\)"
    r"|(?P<d3>\\begin\{(?P<env>(?:equation|align|gather|multline|alignat)\*?)\}.+?\\end\{(?P=env)\})"
    r"|(?<![\w$\\])\$(?=[^\s$])(?P<i2>(?:\\.|[^$\\`])*?)(?<=\S)\$(?![\w$])")

# TeX without delimiters needs one of these commands and only formula-like
# neighbours. Words, any other script and Windows paths end the formula.
COMMAND = re.compile(
    r"\\(?:[dt]?frac|sqrt|sum|prod|o?int|i{2,3}nt|lim|partial|nabla|infty|hbar|ell|vec|hat|bar|dot|ddot|tilde|"
    r"overline|underline|mathbf|mathrm|mathcal|mathbb|boldsymbol|left|right|begin|cdot|times|pm|mp|approx|equiv|"
    r"neq?|leq?|geq?|ll|gg|sim|propto|in|to|rightarrow|Rightarrow|langle|rangle|[a-z]?matrix|"
    r"alpha|beta|gamma|delta|(?:var)?epsilon|zeta|eta|(?:var)?theta|iota|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|"
    r"upsilon|(?:var)?phi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega|"
    r"sin|cos|tan|ln|log|exp|p?dv|ket|bra|braket|grad|abs|norm)(?![a-zA-Z])")
PATH = re.compile(r"(?:^|[^\\a-zA-Z])[a-zA-Z]:\\|^\\\\\w")
WORD = re.compile(r"\W*(?:am|an|as|at|be|by|do|go|he|if|in|is|it|me|my|no|of|ok|on|or|so|to|up|us|vs|we)\W*", re.I)
COMMANDS = re.compile(r"\\(?:text|mathrm|operatorname|begin|end)\*?\{[^{}]*\}|\\[a-zA-Z]+|\\.")


def words(text):
    """Split at spaces outside braces and environments, keeping the spaces."""
    parts, start, depth = [], 0, 0
    for match in re.finditer(r"\\begin\{|\\end\{|\\left\b|\\right\b|\\.|[{}]|\s+", text):
        found = match.group()
        if found == "{":
            depth += 1
        elif found in (r"\begin{", r"\left"):
            depth += 2 if found.endswith("{") else 1
        elif found == "}":
            depth = max(0, depth - 1)
        elif found == r"\right":
            depth = max(0, depth - 1)
        elif found == r"\end{":
            # Closes the environment. Its own brace pair is still open.
            depth = max(1, depth)
        elif found.isspace() and not depth:
            parts += [text[start:match.start()], found]
            start = match.end()
    return parts + [text[start:]]


def formula_like(word):
    if PATH.search(word) or ("\\" not in word and WORD.fullmatch(word)):
        return False
    rest = COMMANDS.sub(" ", word)
    return rest.isascii() and not re.search(r"[a-zA-Z]{3}|[`\"#$%@?;\\]|://", rest)


def bare(text):
    """Find undelimited formulas. Yields (is_formula, text) pieces."""
    if not COMMAND.search(text):
        return [(False, text)]
    pieces, plain, run = [], "", []

    def flush():
        nonlocal plain
        body = "".join(run)
        run.clear()
        # A leading article or trailing punctuation belongs to the sentence.
        match = re.fullmatch(r"((?:[aAI]\s+(?=[\\\w(]))?)(.*?)((?:\s+a)?[\s.,:]*)", body, re.S)
        before, tex, after = match.groups()
        if tex and COMMAND.search(tex):
            pieces.extend([(False, plain + before), (True, tex)])
            plain = after
        else:
            plain += body

    parts = words(text)
    for index in range(0, len(parts), 2):
        word, space = parts[index], parts[index+1] if index+1 < len(parts) else ""
        if formula_like(word):
            run.append(word + space)
            if re.search(r"[^\\][,.:!]$", word):
                flush()
        else:
            flush()
            plain += word + space
    flush()
    return pieces + [(False, plain)]


def split(text):
    """Return [(kind, source, tex)] where kind is text, inline or display."""
    result, at = [], 0
    for match in DELIMITED.finditer(text):
        if match["code"]:
            continue
        kind = "inline" if match["i1"] or match["i2"] else "display"
        tex = next(match[k] for k in ("d1", "d2", "i1", "i2", "d3") if match[k])
        result += [("text", text[at:match.start()], None), (kind, match.group(), tex.strip())]
        at = match.end()
    if at:
        result.append(("text", text[at:], None))
    elif "`" in text:
        result = [("text", text, None)]
    else:
        found = bare(text)
        alone = not any(piece.strip() for formula, piece in found if not formula)
        result = [("display" if alone else "inline", piece, piece) if formula else ("text", piece, None)
                  for formula, piece in found]
    return [part for part in result if part[1]]


class Renderer:
    """One private Node process, started for the first formula."""
    def __init__(self, node=None):
        # The verified runtime beside the helpers. Never a system Node.
        self.node = Path(node) if node else HERE.parent / "node"
        self.child = None
        self.starts = 0
        self.cache = {}

    def start(self):
        if self.child:
            return True
        if self.starts >= 3 or not self.node.is_file() or not (HERE / "mathjax").is_dir():
            return False
        self.starts += 1
        self.child = subprocess.Popen(
            [str(self.node), "--permission", "--allow-fs-read=" + str(HERE), str(HERE / "math-worker.cjs")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={}, cwd="/")
        return True

    def ask(self, tex, display):
        """The label waits for this. A stuck formula ends its process."""
        try:
            if not self.start():
                return {}
            self.child.stdin.write(json.dumps({"tex": tex, "display": display}).encode() + b"\n")
            self.child.stdin.flush()
            end, data = time.monotonic() + 1.5, b""
            while not data.endswith(b"\n"):
                left = end - time.monotonic()
                if left <= 0 or not select.select([self.child.stdout], [], [], left)[0]:
                    raise TimeoutError
                chunk = self.child.stdout.read1(65536)
                if not chunk or len(data) > 4_000_000:
                    raise EOFError
                data += chunk
            return json.loads(data)
        except (OSError, ValueError, EOFError):
            self.close()
            return {}

    def formula(self, tex, display):
        key = tex, display
        if key not in self.cache:
            if len(self.cache) >= 200:
                self.cache.clear()
            self.cache[key] = self.ask(tex, display) if len(tex) <= MAX_LENGTH else {}
        return self.cache[key]

    def close(self):
        child, self.child = self.child, None
        if child:
            child.kill()
            child.stdin.close()
            child.stdout.close()
            child.wait()


class LabelMath:
    def __init__(self, gdk, pixbuf, limit, node=None):
        import cairo  # noqa: F401  The draw handler needs its GI bridge.
        import gi
        gi.require_foreign("cairo")
        gi.require_version("Pango", "1.0")
        from gi.repository import Pango
        self.pango, self.gdk, self.pixbuf, self.limit = Pango, gdk, pixbuf, limit
        self.renderer = Renderer(node)

    def picture(self, tex, display, scale):
        """Return (pixbuf, width, ascent, height) in label pixels, or None."""
        shape = self.renderer.formula(tex, display) if tex else None
        if not shape or not 0 < shape["width"] < 200_000 or not 0 < shape["ascent"] + shape["descent"] < 100_000:
            return None
        unit = EM / 1000
        unit *= min(1, self.limit / (shape["width"] * unit))
        if unit < EM / 1000 * .6:
            return None  # Too small to read. The source is more useful.
        width = max(1, math.ceil(shape["width"] * unit))
        ascent, descent = (math.ceil(shape[k] * unit) for k in ("ascent", "descent"))
        height = max(1, ascent + descent)
        # Pad the view to whole pixels so the baseline stays on the text's.
        box = f'viewBox="0 {-ascent / unit:.2f} {width / unit:.2f} {height / unit:.2f}"'
        svg = re.sub(r"^<svg [^>]*>", f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * scale}" '
                     f'height="{height * scale}" {box}>', shape["svg"], count=1)
        # Only drawing elements from the pinned renderer reach the SVG loader.
        if not set(re.findall(r"<([^\s/>]+)", svg)) <= {"svg", "g", "path", "rect", "text", "line", "polygon", "ellipse"}:
            return None
        loader = self.pixbuf.PixbufLoader.new_with_type("svg")
        try:
            loader.write(re.sub('currentColor|(?<=fill=")black(?=")', COLOR, svg).encode())
        finally:
            loader.close()
        return loader.get_pixbuf(), width, ascent, height

    def show(self, label, text):
        parts = split(text)
        shown, size, formulas = [], 0, {}
        attributes = self.pango.AttrList()
        for index, (kind, source, tex) in enumerate(parts):
            picture = None
            if kind != "text" and len(formulas) < MAX_FORMULAS:
                picture = self.picture(tex, kind == "display", label.get_scale_factor())
            if picture is None:
                # The line break next to a display formula replaces the space.
                piece, offset = source.lstrip() if shown and shown[-1].endswith("\n") else source, 0
            else:
                before = parts[index-1][1] if index else " "
                after = parts[index+1][1] if index+1 < len(parts) else " "
                if kind == "display":
                    lead = "\n" if shown and not shown[-1].endswith("\n") else ""
                    tail = "\n" if after.strip() else ""
                    if index+1 < len(parts) and re.match(r"\s*[.,;:!?]+\s*$", after):
                        tail = JOIN
                else:
                    # Keep a prefix, bracket or full stop on the same line.
                    lead = "" if before[-1:].isspace() else JOIN
                    tail = "" if after[:1].isspace() else JOIN
                piece, offset = lead + OBJECT + tail, len(lead.encode())
                _, width, ascent, height = picture
                area = self.pango.Rectangle()
                gap = 5 if kind == "display" else 1
                area.x, area.y = 0, -(ascent + gap) * self.pango.SCALE
                area.width, area.height = width * self.pango.SCALE, (height + 2*gap) * self.pango.SCALE
                shape = self.pango.attr_shape_new(area, area)
                shape.start_index = size + offset
                shape.end_index = size + offset + len(OBJECT.encode())
                attributes.insert(shape)
                formulas[shape.start_index] = *picture, kind == "display" and tail != JOIN
            shown.append(piece)
            size += len(piece.encode())
        if not hasattr(label, "formulas"):
            label.connect_after("draw", self.paint)
        label.formulas = formulas
        label.set_text("".join(shown) if formulas else text)
        label.set_attributes(attributes if formulas else None)
        label.get_accessible().set_name(text)

    def paint(self, label, context):
        if not label.formulas:
            return False
        layout = label.get_layout()
        left, top = label.get_layout_offsets()
        area = label.get_allocation()
        cursor = layout.get_iter()
        while True:
            picture = label.formulas.get(cursor.get_index())
            if picture:
                image, width, ascent, _, centred = picture
                place = layout.index_to_pos(cursor.get_index())
                x = left - area.x + min(place.x, place.x + place.width) / self.pango.SCALE
                if centred:
                    # Alone on its line, in a paragraph of either direction.
                    x = left - area.x + (max(layout.get_width(), layout.get_size()[0]) / self.pango.SCALE - width) / 2
                y = top - area.y + cursor.get_baseline() / self.pango.SCALE - ascent
                surface = self.gdk.cairo_surface_create_from_pixbuf(
                    image, label.get_scale_factor(), label.get_window())
                context.set_source_surface(surface, round(x), round(y))
                context.paint()
            if not cursor.next_char():
                return False

    def close(self):
        self.renderer.close()
