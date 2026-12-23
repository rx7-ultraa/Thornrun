#!/usr/bin/env python3
"""Thorn Run: a tiny pixel-art endless runner for the terminal.

Run:  python3 thornrun.py          (start screen)
      python3 thornrun.py --auto   (start in autopilot)
"""
import math
import os
import random
import select
import shutil
import signal
import sys
import termios
import time
import tty

FPS = 60
DT = 1 / FPS
HEIGHT = 44                 # canvas height in pixels (2 pixels per text row)
GROUND = 40                 # y of the ground line
PX = 10                     # player's x position
JUMP_H, AIR = 26, 0.72      # jump height (px) and time in the air (s)
GRAVITY = 8 * JUMP_H / AIR ** 2
JUMP_V = 4 * JUMP_H / AIR
START_SPEED, MAX_SPEED, ACCEL = 68.0, 135.0, 1.1
MIN_COLS, MIN_ROWS = 80, 24
HISCORE_FILE = os.path.expanduser("~/.thornrun_hi")

BG = (26, 27, 38)
TEXT = (192, 202, 245)
DIM = (110, 118, 160)
SAND = (196, 160, 112)
PEBBLE = (112, 94, 78)
STAR = (70, 76, 112)
COLORS = {
    "G": (72, 201, 176), "D": (38, 128, 118), "L": (190, 236, 200),
    "O": (255, 150, 80), "E": (255, 255, 255), "K": (20, 20, 30),
    "C": (120, 190, 80), "c": (72, 132, 58), "F": (245, 110, 150),
}

BODY = [
    "........OO..........",
    ".....OO.OOOO.OO.....",
    ".....OOOGGGGOOO.....",
    "....OGGGGGGGGGOGGGG.",
    "O.O.GGGGGGGGGGGGGEKG",
    ".GGGGGGGGGGGGGGGGGGG",
    "..GGGGGGGGGGGGGGGGG.",
    "....GGLLLLLLLGGG....",
    ".....LLLLLLLLLG.....",
]
RUN_A = BODY + [
    ".....GG.DD...GG.DD..",
    "....GG...DD.GG...DD.",
    "....GGG.....GGG.....",
]
RUN_B = BODY + [
    "......GGD.....GGD...",
    "......GGD.....GGD...",
    "......GGG.....GGG...",
]
SMALL = [
    "..F..",
    "..C..",
    "..Cc.",
    "C.Cc.",
    "C.CcC",
    "CCCcC",
    "..CCC",
    "..Cc.",
    "..Cc.",
]
BIG = [
    "....F....",
    "...CCc...",
    "...CCc...",
    "...CCc.CC",
    "CC.CCc.CC",
    "CC.CCc.CC",
    "CC.CCc.CC",
    "CC.CCcCCc",
    "CCCCCCCc.",
    ".cCCCc...",
    "...CCc...",
    "...CCc...",
    "...CCc...",
]


def mask(sprite):
    return [(x, y) for y, row in enumerate(sprite)
            for x, ch in enumerate(row) if ch != "."]


def cluster(sprite, n):
    """Join n cacti side by side, one pixel apart."""
    return [".".join([row] * n) for row in sprite]


CLUSTERS = [cluster(SMALL, n) for n in (1, 2, 3)] + [cluster(BIG, n) for n in (1, 2)]
PLAYER_W, PLAYER_H = len(RUN_A[0]), len(RUN_A)


class Game:
    def __init__(self, width, auto=False, seed=None):
        self.width = width
        self.auto = auto
        self.rng = random.Random(seed)
        self.best = load_best()
        self.stars = [(self.rng.randrange(1000), self.rng.randrange(3, 24)) for _ in range(60)]
        self.reset()
        self.state = "play" if auto else "title"

    def reset(self):
        self.y = self.vy = self.dist = self.clock = self.buffer = 0.0
        self.speed = START_SPEED
        self.obstacles = []          # [x, sprite]
        self.gap = 40.0
        self.state = "play"
        self.used_auto = self.auto

    @property
    def score(self):
        return int(self.dist / 8)

    def press_jump(self):
        if self.state in ("title", "over"):
            self.reset()
        elif self.state == "play" and not self.auto:
            self.buffer = 0.12      # a slightly early press still counts

    def toggle_auto(self):
        self.auto = not self.auto
        self.used_auto |= self.auto
        if self.state in ("title", "over"):
            self.reset()

    def spawn(self):
        # Only offer cactus groups that can be cleared at the current speed.
        fair = []
        for s in CLUSTERS:
            airtime = AIR * math.sqrt(1 - len(s) / JUMP_H)
            if len(s[0]) + PLAYER_W + 3 <= self.speed * airtime:
                fair.append(s)
        self.obstacles.append([float(self.width), self.rng.choice(fair)])
        self.gap = self.speed * (AIR + 0.2 + self.rng.random() * 0.8)

    def autopilot(self):
        for x, s in self.obstacles:
            if x + len(s[0]) > PX:
                # Take off so the top of the jump is over the cactus.
                ahead = (x + len(s[0]) / 2) - (PX + PLAYER_W / 2)
                return ahead <= self.speed * AIR / 2
        return False

    def sprite(self):
        if self.y > 0 or self.state != "play":
            return RUN_A
        return RUN_A if int(self.dist / 7) % 2 else RUN_B

    def collided(self):
        top = GROUND - PLAYER_H - round(self.y)
        body = None
        for x, s in self.obstacles:
            ox, oy = round(x), GROUND - len(s)
            if ox >= PX + PLAYER_W or ox + len(s[0]) <= PX:
                continue
            body = body or {(PX + i, top + j) for i, j in mask(self.sprite())}
            if any((ox + i, oy + j) in body for i, j in mask(s)):
                return True
        return False

    def update(self, dt):
        if self.state != "play":
            return
        self.clock += dt
        self.speed = min(MAX_SPEED, self.speed + ACCEL * dt)
        move = self.speed * dt
        self.dist += move

        if self.y == 0 and (self.buffer > 0 or (self.auto and self.autopilot())):
            self.vy, self.buffer = JUMP_V, 0.0
        self.buffer = max(0.0, self.buffer - dt)
        if self.vy or self.y:
            self.y += self.vy * dt - GRAVITY * dt * dt / 2
            self.vy -= GRAVITY * dt
            if self.y <= 0:
                self.y = self.vy = 0.0

        for o in self.obstacles:
            o[0] -= move
        self.obstacles = [o for o in self.obstacles if o[0] + len(o[1][0]) > 0]
        self.gap -= move
        if self.gap <= 0:
            self.spawn()

        if self.collided():
            self.state = "over"
            if not self.used_auto and self.score > self.best:
                self.best = self.score
                save_best(self.best)

    def pixels(self):
        w = self.width
        img = [[BG] * w for _ in range(HEIGHT)]

        def put(x, y, c):
            if 0 <= x < w and 0 <= y < HEIGHT:
                img[y][x] = c

        def draw(sprite, x, y):
            for j, row in enumerate(sprite):
                for i, ch in enumerate(row):
                    if ch != ".":
                        put(x + i, y + j, COLORS[ch])

        for sx, sy in self.stars:                       # slow parallax
            put(int(sx - self.dist * 0.08) % max(w, 1000), sy, STAR)
        for x in range(w):
            put(x, GROUND, SAND)
            world = x + int(self.dist)
            h = (world * 2654435761 >> 7) % 97
            if h < 9:
                put(x, GROUND + 2 + h % 2, PEBBLE)
        for x, s in self.obstacles:
            draw(s, round(x), GROUND - len(s))
        draw(self.sprite(), PX, GROUND - PLAYER_H - round(self.y))
        return img


def load_best():
    try:
        with open(HISCORE_FILE) as f:
            return int(f.read())
    except (OSError, ValueError):
        return 0


def save_best(n):
    try:
        with open(HISCORE_FILE, "w") as f:
            f.write(str(n))
    except OSError:
        pass


class Screen:
    """Draws with half blocks and only rewrites the cells that changed."""

    def __init__(self):
        self.prev = {}

    def clear(self):
        self.prev = {}
        sys.stdout.write("\x1b[0m\x1b[48;2;%d;%d;%dm\x1b[2J" % BG)

    def show(self, cells):
        out = ["\x1b[?2026h"]           # synchronized update: no tearing
        cursor = color = None
        for pos, cell in cells.items():
            if self.prev.get(pos) == cell:
                continue
            row, col = pos
            ch, fg, bg = cell
            if cursor != pos:
                out.append("\x1b[%d;%dH" % (row + 1, col + 1))
            if color != (fg, bg):
                out.append("\x1b[38;2;%d;%d;%d;48;2;%d;%d;%dm" % (fg + bg))
                color = (fg, bg)
            out.append(ch)
            cursor = (row, col + 1)
        out.append("\x1b[?2026l")
        self.prev = cells
        sys.stdout.write("".join(out))
        sys.stdout.flush()


def compose(game, scale, cols, rows, paused):
    img = game.pixels()
    if scale > 1:
        img = [[c for c in line for _ in range(scale)] for line in img for _ in range(scale)]
    canvas_rows = len(img) // 2
    left = (cols - len(img[0])) // 2
    top = (rows - canvas_rows) // 2
    blank = (" ", BG, BG)
    cells = {(r, c): blank for r in range(rows) for c in range(cols)}
    for r in range(canvas_rows):
        for c, (a, b) in enumerate(zip(img[2 * r], img[2 * r + 1])):
            cells[(top + r, left + c)] = (" ", a, a) if a == b else ("▀", a, b)

    def text(row, col, s, fg=TEXT):
        for i, ch in enumerate(s):
            if 0 <= row < rows and 0 <= col + i < cols:
                cells[(row, col + i)] = (ch, fg, BG)

    def centre(row, s, fg=TEXT):
        text(row, (cols - len(s)) // 2, s, fg)

    mode = "AUTOPILOT" if game.auto else "MANUAL"
    text(0, 2, "THORN RUN  [%s]" % mode, COLORS["G"])
    score = "BEST %05d   SCORE %05d" % (game.best, game.score)
    text(0, cols - len(score) - 2, score)
    centre(rows - 1, "SPACE/UP jump   A autopilot   P pause   R restart   Q quit", DIM)

    mid = top + canvas_rows // 3
    if game.state == "title":
        centre(mid, "T H O R N   R U N", COLORS["O"])
        centre(mid + 2, "SPACE to play   -   A to watch the autopilot")
    elif game.state == "over":
        centre(mid, "G A M E   O V E R", COLORS["F"])
        centre(mid + 2, "SPACE to run again")
    elif paused:
        centre(mid, "P A U S E D", COLORS["O"])
    return cells


def read_keys(fd):
    keys = []
    if select.select([fd], [], [], 0)[0]:
        data = os.read(fd, 256).decode(errors="ignore")
        data = data.replace("\x1b[A", " ").replace("\x1bOA", " ")
        keys = list(data.lower())
    return keys


def main():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("Please run this directly in a terminal.")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(0))
    screen, game = Screen(), None
    size, paused = None, False
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[?7l")
        next_frame = time.monotonic()
        while True:
            keys = read_keys(fd)
            if "q" in keys:
                break
            cols, rows = shutil.get_terminal_size()
            if (cols, rows) != size:
                size = (cols, rows)
                screen.clear()
            if cols < MIN_COLS or rows < MIN_ROWS:
                sys.stdout.write("\x1b[H\x1b[38;2;255;255;255mEnlarge the window or shrink "
                                 "the font: need %dx%d, have %dx%d  (Q quits)\x1b[K"
                                 % (MIN_COLS, MIN_ROWS, cols, rows))
                sys.stdout.flush()
                screen.prev = {}
                time.sleep(0.1)
                next_frame = time.monotonic()
                continue
            scale = max(1, min(cols // 100, (rows - 2) // (HEIGHT // 2)))
            width = min(cols // scale, 220)
            if game is None:
                game = Game(width, auto="--auto" in sys.argv)
            game.width = width

            for k in keys:
                if k == "p" and game.state == "play":
                    paused = not paused
                elif k == "a":
                    game.toggle_auto()
                    paused = False
                elif k == "r":
                    game.reset()
                    paused = False
                elif k in (" ", "w") and not paused:
                    game.press_jump()

            if not paused:
                game.update(DT)
            screen.show(compose(game, scale, cols, rows, paused))

            next_frame += DT
            delay = next_frame - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_frame = time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sys.stdout.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
