"""
PokerViewer.py - watch your poker agents play. Works with the agent-based PokerV3.py.

Keep Cards.py, PokerV3.py, Agents.py (and your *.pt files) in one folder with this file:
    python PokerViewer.py                    (or: python PokerViewer.py path/to/PokerV3.py)

On start you get a setup screen: choose the number of players, give every seat an agent
(Random, or any *.pt checkpoint saved from PGAgent.net.state_dict()), and pick the game mode.

Nothing in your project is modified. The viewer creates a PokerGame, assigns the agents
to its players, and wraps some of the game's methods (on the instance only) so the game
can pause after each step while the window draws it.

Methods it hooks (by name):
  newHand  PostBlinds  DealFirstCards  DealRiver  GetAction  putChips  BettingRound
  ReturnUncalledBet  pay_winners  CheckPlayerBust  playHand
Actions it understands (as in PokerV3.py):
  0 = fold, 1 = check/call, 2 = raise 1/2 pot, 3 = raise pot, 4 = all in
Attributes it reads: players, river, pot, bigBlind and per player: name, chipcount, hand,
status, folded, all_in, totalBet, bet_this_round, startingChips.
If you rename one of these, adjust it in the Runner class below.
"""
import glob
import importlib.util
import inspect
import math
import os
import queue
import re
import sys
import threading
import traceback
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog

HAND_NAMES = {1: "Royal Flush", 2: "Straight Flush", 3: "Four of a Kind", 4: "Full House",
              5: "Flush", 6: "Straight", 7: "Three of a Kind", 8: "Two Pair",
              9: "Pair", 10: "High Card"}
STREETS = {0: "Pre-flop", 3: "Flop", 4: "Turn", 5: "River"}
MAX_PLAYERS = 8


# ----------------------------------------------------------------------------
# Loading your project
# ----------------------------------------------------------------------------
def load_engine(path):
    path = os.path.abspath(path)
    folder = os.path.dirname(path)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location("poker_engine", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def try_import_agents():
    """Agents.py needs PyTorch. If that is missing the viewer still works with Random agents."""
    try:
        import Agents
        import torch
        return Agents, torch, None
    except Exception as e:      # noqa: BLE001
        return None, None, e


def hand_name(player):
    status = getattr(player, "status", None)
    if status:
        return HAND_NAMES.get(status[0] if isinstance(status, tuple) else status, "")
    return ""


# ----------------------------------------------------------------------------
# Game runner: plays the game in a thread and pauses after each step
# ----------------------------------------------------------------------------
class StopGame(BaseException):
    """Raised inside the game thread to abandon a game."""


class Runner:
    def __init__(self, engine, cfg, agents, tags):
        self.cfg = cfg
        self.game = engine.PokerGame(playerNum=cfg["n"], startingChips=cfg["chips"],
                                     smallBlind=cfg["sb"], bigBlind=cfg["bb"])
        self.seats = list(self.game.players)     # fixed screen positions
        for p, agent in zip(self.seats, agents):
            p.agent = agent
        self.tags = {p.name: t for p, t in zip(self.seats, tags)}   # name -> (text, is_bot)
        self.profit = {p.name: 0 for p in self.seats}               # chips won/lost, all hands
        self.hands_done = 0
        self.q = queue.Queue()
        self.go = threading.Semaphore(0)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.started = False
        self.stopped = False
        self.hand = 0
        self.phase = "Pre-flop"
        self.shown = 0            # how many board cards the viewer has revealed
        self.last = {}            # player name -> last action text
        self.pending = None
        self.pots_paid = 0
        self.install_hooks()

    # -- thread plumbing --------------------------------------------------------
    def fetch(self):
        if not self.started:
            self.started = True
            self.thread.start()
        else:
            self.go.release()
        return self.q.get()

    def stop(self):
        self.stopped = True
        self.go.release()

    def _run(self):
        try:
            if self.cfg["reset"]:
                while True:
                    self.game.playHand(resetStacks=True)
            else:
                self.game.playGame()
            self.q.put(("done", None))
        except StopGame:
            pass
        except BaseException:
            self.q.put(("error", traceback.format_exc()))

    def emit(self, message, acting=None, reveal=False, winners=(), slow=False):
        if self.stopped:
            raise StopGame
        self.q.put(("event", {"message": message, "phase": self.phase, "hand": self.hand,
                              "acting": acting, "reveal": reveal,
                              "winners": list(winners), "slow": slow}))
        self.go.acquire()
        if self.stopped:
            raise StopGame

    # -- hooks ------------------------------------------------------------------
    def hook(self, name, before=None, after=None):
        orig = getattr(self.game, name)
        sig = inspect.signature(orig)

        def wrapper(*a, **k):
            args = list(sig.bind(*a, **k).arguments.values())
            if before:
                before(*args)
            result = orig(*a, **k)
            if after:
                after(result, *args)
            return result
        setattr(self.game, name, wrapper)

    def alive(self):
        return [p for p in self.game.players if not p.folded]

    def flush(self, amount=None):
        """Report the last agent action (called once the game has applied it)."""
        if not self.pending:
            return
        player, action, call_amount = self.pending
        self.pending = None
        if action == 0:
            text = "Fold"
        elif action == 1:
            amt = amount if amount is not None else max(call_amount, 0)
            text = "Check" if amt == 0 else f"Call {amt}"
        elif action == 2:
            text = f"Raise \u00bd pot to {player.bet_this_round}"
        elif action == 3:
            text = f"Raise pot to {player.bet_this_round}"
        elif action == 4:
            text = f"All in {player.bet_this_round}"
        else:
            text = f"Action {action}"
        if action in (1, 2, 3) and player.all_in:
            text += " (all in)"
        self.last[player.name] = text
        self.emit(f"{player.name}: {text}", acting=player.name)

    def install_hooks(self):
        g = self.game

        def after_new_hand(_r, *rest):
            self.hand += 1
            self.phase = "Pre-flop"
            self.shown = 0
            self.pots_paid = 0
            self.last.clear()
            self.emit(f"Hand {self.hand} begins (dealer: {g.players[0].name})")

        def after_blinds(_r):
            n = len(g.players)
            sb, bb = (g.players[0], g.players[1]) if n == 2 else (g.players[1], g.players[2])
            self.emit(f"Blinds: {sb.name} posts {sb.totalBet}, {bb.name} posts {bb.totalBet}")

        def after_first_cards(_r):
            self.emit("Cards dealt")

        def after_river(_r, n=None):
            self.phase = STREETS.get(len(g.river), self.phase)
            if len(self.alive()) > 1:        # nothing to watch if everyone folded
                self.shown = len(g.river)
                self.emit(f"{self.phase}: board card(s) dealt")

        def before_action(*_a):
            self.flush()

        def after_action(action, player, legal, current_bet):
            self.pending = (player, action, current_bet - player.bet_this_round)

        def after_chips(_r, player, amount):
            # check / call / raise / all-in all end up in putChips; a fold does not
            if self.pending and self.pending[0] is player and self.pending[1] != 0:
                self.flush(amount)

        def after_round(_r, *rest):
            self.flush()
            self.last.clear()

        uncalled_before = {}

        def before_uncalled(*_a):
            uncalled_before.clear()
            uncalled_before.update({p.name: p.chipcount for p in g.players})

        def after_uncalled(_r):
            for p in g.players:
                if p.chipcount > uncalled_before.get(p.name, p.chipcount):
                    self.phase = "Showdown"
                    self.emit(f"{p.name} gets back an uncalled bet of "
                              f"{p.chipcount - uncalled_before[p.name]}", winners=[p.name])

        def after_pay(_r, winners, amount):
            self.phase = "Showdown"
            self.pots_paid += 1
            label = "the main pot" if self.pots_paid == 1 else f"side pot {self.pots_paid - 1}"
            reveal = len(self.alive()) > 1
            if reveal:
                self.shown = len(g.river)
            names = " & ".join(w.name for w in winners)
            verb = "win" if len(winners) > 1 else "wins"
            msg = f"{names} {verb} {amount} from {label}"
            if reveal and hand_name(winners[0]):
                msg += f" with {hand_name(winners[0])}"
            elif not reveal:
                msg += " (everyone else folded)"
            self.emit(msg, reveal=reveal, winners=[w.name for w in winners], slow=True)

        bust_before = {}

        def before_bust(*_a):
            bust_before["names"] = {p.name for p in g.players}

        def after_bust(_r):
            gone = bust_before["names"] - {p.name for p in g.players}
            if gone:
                self.phase = "Showdown"
                self.emit("Busted: " + ", ".join(sorted(gone)))

        def after_play_hand(_r, *rest):
            for p in g.players:
                self.profit[p.name] = self.profit.get(p.name, 0) + (p.chipcount - p.startingChips)
            self.hands_done += 1

        self.hook("newHand", after=after_new_hand)
        self.hook("PostBlinds", after=after_blinds)
        self.hook("DealFirstCards", after=after_first_cards)
        self.hook("DealRiver", after=after_river)
        self.hook("GetAction", before=before_action, after=after_action)
        self.hook("putChips", after=after_chips)
        self.hook("BettingRound", after=after_round)
        self.hook("ReturnUncalledBet", before=before_uncalled, after=after_uncalled)
        self.hook("pay_winners", after=after_pay)
        self.hook("CheckPlayerBust", before=before_bust, after=after_bust)
        self.hook("playHand", after=after_play_hand)


# ----------------------------------------------------------------------------
# Look & feel
# ----------------------------------------------------------------------------
C = dict(bg="#0d1117", panel="#161b22", panel2="#1c2430", border="#2d333b",
         text="#e6edf3", muted="#8b949e", accent="#2ea043", accent_hi="#3fb950",
         gold="#e3b341", red="#f85149", blue="#58a6ff", purple="#bc8cff", orange="#f0883e")
AVATAR = ["#58a6ff", "#f0883e", "#bc8cff", "#3fb950", "#ff7b72", "#d2a8ff", "#e3b341", "#79c0ff"]
SUIT_SYMBOL = {"Hearts": "\u2665", "Diamonds": "\u2666", "Clubs": "\u2663", "Spades": "\u2660"}
SUIT_RED, SUIT_BLACK, SUIT_DIM = "#d1242f", "#1f2328", "#8c959f"
RANK_SHORT = {"Jack": "J", "Queen": "Q", "King": "K", "Ace": "A"}
FAMILY = "Helvetica"


def pick_family(root):
    fams = set(tkfont.families(root))
    for f in ("Inter", "SF Pro Text", "Segoe UI", "Helvetica Neue", "Roboto", "DejaVu Sans", "Helvetica"):
        if f in fams:
            return f
    return "Helvetica"


def mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def nice_name(text):
    """'player3' -> 'Player 3' anywhere in a name or message."""
    return re.sub(r"\bplayer(\d+)", r"Player \1", text)


class Btn(tk.Label):
    """Flat button with hover effect."""

    def __init__(self, parent, text, command, primary=False, width=None):
        super().__init__(parent, text=text, padx=16, pady=7, cursor="hand2",
                         font=(FAMILY, 10, "bold"), width=width)
        self.command = command
        self.restyle(primary)
        self.bind("<Enter>", lambda e: self.config(bg=self.hover))
        self.bind("<Leave>", lambda e: self.config(bg=self.base))
        self.bind("<ButtonRelease-1>", lambda e: self.command())

    def restyle(self, primary):
        self.base = C["accent"] if primary else "#21262d"
        self.hover = C["accent_hi"] if primary else "#30363d"
        self.config(bg=self.base, fg="white" if primary else C["text"])


class SpeedSlider(tk.Canvas):
    """Small flat slider with get()/set(), values 1-10."""

    def __init__(self, parent, length=170):
        super().__init__(parent, width=length, height=26, bg=C["bg"], highlightthickness=0, cursor="hand2")
        self.length, self.value = length, 5
        self.bind("<Button-1>", self.pick)
        self.bind("<B1-Motion>", self.pick)
        self.draw()

    def pick(self, e):
        x = min(max(e.x, 10), self.length - 10)
        self.value = 1 + round((x - 10) / (self.length - 20) * 9)
        self.draw()

    def get(self):
        return self.value

    def set(self, v):
        self.value = v
        self.draw()

    def draw(self):
        self.delete("all")
        x = 10 + (self.value - 1) / 9 * (self.length - 20)
        self.create_line(10, 13, self.length - 10, 13, fill="#30363d", width=4, capstyle="round")
        self.create_line(10, 13, x, 13, fill=C["accent_hi"], width=4, capstyle="round")
        self.create_oval(x - 8, 5, x + 8, 21, fill="#e6edf3", outline="#0d1117", width=2)


# ----------------------------------------------------------------------------
# App: switches between setup screen and game view
# ----------------------------------------------------------------------------
class App:
    def __init__(self, root, engine, engine_path):
        global FAMILY
        self.root = root
        self.engine = engine
        self.folder = os.path.dirname(os.path.abspath(engine_path))
        self.agents_mod, self.torch, self.agents_err = try_import_agents()
        self._nets = {}
        FAMILY = pick_family(root)
        root.title("Poker Viewer")
        root.configure(bg=C["bg"])
        root.geometry("1280x800")
        root.minsize(1020, 700)
        self.view = None
        self.last_setup = None
        self.show_setup()

    # -- agents -----------------------------------------------------------------
    def checkpoint_files(self):
        if self.agents_mod is None:
            return []
        return sorted(glob.glob(os.path.join(self.folder, "*.pt")))

    def load_net(self, path):
        if path not in self._nets:
            torch = self.torch
            sd = torch.load(path, map_location="cpu")
            if isinstance(sd, torch.nn.Module):
                net = sd
            else:
                hidden = sd["body.0.weight"].shape[0]
                net = self.agents_mod.PolicyNet(self.engine.OBS_DIM, self.engine.N_ACTIONS, hidden=hidden)
                net.load_state_dict(sd)
            net.eval()
            self._nets[path] = net
        return self._nets[path]

    def make_agent(self, path):
        if path is None:
            return self.engine.RandomAgent()
        return self.agents_mod.FrozenAgent(self.load_net(path))

    # -- screens ----------------------------------------------------------------
    def clear(self):
        if self.view is not None:
            if hasattr(self.view, "close"):
                self.view.close()
            self.view.destroy()
            self.view = None

    def show_setup(self):
        self.clear()
        self.view = SetupView(self.root, self)

    def start_game(self, cfg, agents, tags):
        self.clear()
        self.view = GameView(self.root, self.engine, cfg, agents, tags, self.show_setup)


# ----------------------------------------------------------------------------
# Setup screen
# ----------------------------------------------------------------------------
class SetupView(tk.Frame):
    def __init__(self, root, app):
        super().__init__(root, bg=C["bg"])
        self.pack(fill="both", expand=True)
        self.app = app
        saved = app.last_setup or {}

        # choices: (label, path or None)
        self.choices = [("Random", None)]
        for path in app.checkpoint_files():
            self.add_choice(path)
        for path in saved.get("extra", []):
            self.add_choice(path)
        self.extra = list(saved.get("extra", []))

        self.n = saved.get("n", 2)
        self.reset = saved.get("reset", True)
        default_bot = next((c[0] for c in self.choices if c[1] and os.path.basename(c[1]) == "bot.pt"),
                           self.choices[1][0] if len(self.choices) > 1 else "Random")
        self.vars = [tk.StringVar(value=saved["seats"][i] if i < len(saved.get("seats", [])) else
                                  (default_bot if i == 0 else "Random")) for i in range(MAX_PLAYERS)]

        card = tk.Frame(self, bg=C["panel"], padx=36, pady=28, highlightthickness=1,
                        highlightbackground=C["border"])
        card.place(relx=0.5, rely=0.5, anchor="center")

        tk.Label(card, text="Table setup", bg=C["panel"], fg=C["text"],
                 font=(FAMILY, 22, "bold")).pack(anchor="w")
        tk.Label(card, text="Choose who sits at the table, then press Start.", bg=C["panel"],
                 fg=C["muted"], font=(FAMILY, 11)).pack(anchor="w", pady=(2, 18))

        if app.agents_mod is None:
            tk.Label(card, text=f"Bots unavailable \u2013 could not import Agents.py / PyTorch:\n{app.agents_err}",
                     bg=C["panel"], fg=C["red"], font=(FAMILY, 10), justify="left").pack(anchor="w", pady=(0, 12))

        # number of players
        self.section(card, "PLAYERS")
        row = tk.Frame(card, bg=C["panel"])
        row.pack(anchor="w", pady=(4, 16))
        Btn(row, "\u2212", lambda: self.set_n(self.n - 1)).pack(side="left")
        self.n_label = tk.Label(row, text=str(self.n), bg=C["panel"], fg=C["text"],
                                font=(FAMILY, 18, "bold"), width=3)
        self.n_label.pack(side="left")
        Btn(row, "+", lambda: self.set_n(self.n + 1)).pack(side="left")

        # seats
        self.section(card, "SEATS")
        self.seat_frame = tk.Frame(card, bg=C["panel"])
        self.seat_frame.pack(anchor="w", pady=(4, 6))
        if app.agents_mod is not None:
            Btn(card, "Load .pt checkpoint\u2026", self.load_file).pack(anchor="w", pady=(4, 16))
        else:
            tk.Frame(card, bg=C["panel"], height=12).pack()

        # game settings
        self.section(card, "GAME MODE")
        mrow = tk.Frame(card, bg=C["panel"])
        mrow.pack(anchor="w", pady=(4, 4))
        self.btn_reset = Btn(mrow, "Single hands (stacks reset each hand)", lambda: self.set_mode(True))
        self.btn_reset.pack(side="left")
        self.btn_full = Btn(mrow, "Full game (play until one player has all chips)", lambda: self.set_mode(False))
        self.btn_full.pack(side="left", padx=(8, 0))
        self.set_mode(self.reset)

        frow = tk.Frame(card, bg=C["panel"])
        frow.pack(anchor="w", pady=(14, 0))
        self.chips = self.field(frow, "Starting chips", saved.get("chips", 10000))
        self.sb = self.field(frow, "Small blind", saved.get("sb", 50))
        self.bb = self.field(frow, "Big blind", saved.get("bb", 100))

        self.err = tk.Label(card, text="", bg=C["panel"], fg=C["red"], font=(FAMILY, 10),
                            justify="left", wraplength=620)
        self.err.pack(anchor="w", pady=(12, 0))
        Btn(card, "Start game  \u25b6", self.start, primary=True).pack(anchor="e", pady=(10, 0))

        self.rebuild_seats()

    # -- helpers ----------------------------------------------------------------
    def add_choice(self, path):
        label = f"Bot \u00b7 {os.path.basename(path)}"
        if all(c[1] != path for c in self.choices):
            self.choices.append((label, path))

    def section(self, parent, text):
        tk.Label(parent, text=text, bg=C["panel"], fg=C["muted"],
                 font=(FAMILY, 9, "bold")).pack(anchor="w")

    def field(self, parent, label, default):
        box = tk.Frame(parent, bg=C["panel"])
        box.pack(side="left", padx=(0, 18))
        tk.Label(box, text=label, bg=C["panel"], fg=C["muted"], font=(FAMILY, 9)).pack(anchor="w")
        var = tk.StringVar(value=str(default))
        tk.Entry(box, textvariable=var, width=9, bg=C["bg"], fg=C["text"], insertbackground=C["text"],
                 relief="flat", highlightthickness=1, highlightbackground=C["border"],
                 highlightcolor=C["accent_hi"], font=(FAMILY, 12), justify="center").pack(ipady=5, pady=(2, 0))
        return var

    def set_n(self, n):
        self.n = max(2, min(MAX_PLAYERS, n))
        self.n_label.config(text=str(self.n))
        self.rebuild_seats()

    def set_mode(self, reset):
        self.reset = reset
        self.btn_reset.restyle(reset)
        self.btn_full.restyle(not reset)

    def rebuild_seats(self):
        for w in self.seat_frame.winfo_children():
            w.destroy()
        labels = [c[0] for c in self.choices]
        for i in range(self.n):
            cell = tk.Frame(self.seat_frame, bg=C["panel"])
            cell.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 24), pady=3)
            dot = tk.Canvas(cell, width=18, height=18, bg=C["panel"], highlightthickness=0)
            dot.create_oval(2, 2, 16, 16, fill=AVATAR[i % len(AVATAR)], outline="")
            dot.pack(side="left")
            tk.Label(cell, text=f"Player {i + 1}", bg=C["panel"], fg=C["text"], width=8, anchor="w",
                     font=(FAMILY, 11, "bold")).pack(side="left", padx=(6, 6))
            om = tk.OptionMenu(cell, self.vars[i], *labels)
            om.config(bg="#21262d", fg=C["text"], activebackground="#30363d", activeforeground=C["text"],
                      relief="flat", bd=0, highlightthickness=0, width=18, anchor="w",
                      font=(FAMILY, 10), padx=8, pady=5)
            om["menu"].config(bg="#21262d", fg=C["text"], activebackground=C["accent"],
                              activeforeground="white", bd=0, relief="flat", font=(FAMILY, 10))
            om.pack(side="left")

    def load_file(self):
        path = filedialog.askopenfilename(title="Choose a checkpoint", initialdir=self.app.folder,
                                          filetypes=[("PyTorch checkpoint", "*.pt *.pth"), ("All files", "*.*")])
        if not path:
            return
        self.add_choice(path)
        if path not in self.extra:
            self.extra.append(path)
        label = next(c[0] for c in self.choices if c[1] == path)
        for v in self.vars[:self.n]:
            if v.get() == "Random":
                v.set(label)
                break
        self.rebuild_seats()

    # -- start ------------------------------------------------------------------
    def start(self):
        try:
            chips, sb, bb = int(self.chips.get()), int(self.sb.get()), int(self.bb.get())
        except ValueError:
            self.err.config(text="Chips and blinds must be whole numbers.")
            return
        if not (0 < sb <= bb) or chips < 2 * bb:
            self.err.config(text="Use 0 < small blind \u2264 big blind, and at least 2 big blinds of chips.")
            return
        lookup = {c[0]: c[1] for c in self.choices}
        agents, tags = [], []
        try:
            for i in range(self.n):
                label = self.vars[i].get()
                path = lookup[label]
                agents.append(self.app.make_agent(path))
                tags.append(("Random", False) if path is None else (os.path.splitext(os.path.basename(path))[0], True))
        except Exception as e:      # noqa: BLE001
            self.err.config(text=f"Could not load checkpoint:\n{e}")
            return
        self.app.last_setup = dict(n=self.n, reset=self.reset, chips=chips, sb=sb, bb=bb,
                                   seats=[v.get() for v in self.vars], extra=self.extra)
        cfg = dict(n=self.n, reset=self.reset, chips=chips, sb=sb, bb=bb)
        self.app.start_game(cfg, agents, tags)


# ----------------------------------------------------------------------------
# Game view
# ----------------------------------------------------------------------------
class GameView(tk.Frame):
    def __init__(self, root, engine, cfg, agents, tags, on_setup):
        super().__init__(root, bg=C["bg"])
        self.pack(fill="both", expand=True)
        self.root = root
        self.engine, self.cfg, self.agents, self.tags = engine, cfg, agents, tags
        self.on_setup = on_setup
        self.s = 1.0

        # right sidebar
        side = tk.Frame(self, bg=C["panel"], width=320)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        self.stand_title = tk.Label(side, text="", bg=C["panel"], fg=C["muted"], font=(FAMILY, 9, "bold"))
        self.stand_title.pack(anchor="w", padx=18, pady=(18, 4))
        self.stand = tk.Canvas(side, width=284, height=150, bg=C["panel"], highlightthickness=0)
        self.stand.pack(padx=18)
        tk.Frame(side, bg=C["border"], height=1).pack(fill="x", padx=18, pady=(10, 12))
        tk.Label(side, text="GAME LOG", bg=C["panel"], fg=C["muted"],
                 font=(FAMILY, 9, "bold")).pack(anchor="w", padx=18, pady=(0, 6))
        logwrap = tk.Frame(side, bg=C["panel"])
        logwrap.pack(fill="both", expand=True, padx=(18, 8), pady=(0, 16))
        self.log = tk.Text(logwrap, bg=C["panel"], fg="#c9d1d9", font=(FAMILY, 10), relief="flat",
                           bd=0, highlightthickness=0, wrap="word", state="disabled", padx=0,
                           spacing1=2, cursor="arrow")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("hand", foreground=C["gold"], font=(FAMILY, 10, "bold"), spacing1=12)
        self.log.tag_configure("street", foreground=C["blue"])
        self.log.tag_configure("win", foreground=C["accent_hi"], font=(FAMILY, 10, "bold"))
        self.log.tag_configure("bust", foreground=C["red"])
        self.log.tag_configure("fold", foreground=C["muted"])
        self.log.tag_configure("raise", foreground=C["gold"])
        self.log.tag_configure("muted", foreground=C["muted"])

        # left: table + controls
        left = tk.Frame(self, bg=C["bg"])
        left.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(left, bg=C["bg"], highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.redraw())

        bar = tk.Frame(left, bg=C["bg"])
        bar.pack(fill="x", padx=20, pady=(4, 18))
        self.play_btn = Btn(bar, "\u275a\u275a  Pause", self.toggle_play, primary=True, width=9)
        self.play_btn.pack(side="left")
        Btn(bar, "Step \u25b8", self.step_once).pack(side="left", padx=(8, 0))
        Btn(bar, "Restart", self.new_game).pack(side="left", padx=(8, 0))
        Btn(bar, "\u25c2 Setup", self.on_setup).pack(side="left", padx=(8, 0))
        self.toggle_btn = Btn(bar, "", self.toggle_cards)
        self.toggle_btn.pack(side="right")
        self.speed = SpeedSlider(bar)
        self.speed.pack(side="right", padx=(0, 14))
        tk.Label(bar, text="Speed", bg=C["bg"], fg=C["muted"], font=(FAMILY, 10)).pack(side="right", padx=(0, 8))

        self.show_cards = True
        self.update_toggle()
        self.playing = True
        self.after_id = None
        self.runner = None
        self.new_game()

    def close(self):
        if self.after_id:
            self.root.after_cancel(self.after_id)
            self.after_id = None
        if self.runner:
            self.runner.stop()

    # -- control ----------------------------------------------------------------
    def update_toggle(self):
        self.toggle_btn.config(text=("\u25cf  Cards visible" if self.show_cards else "\u25cb  Cards hidden"))

    def toggle_cards(self):
        self.show_cards = not self.show_cards
        self.update_toggle()
        self.redraw()

    def new_game(self):
        if self.after_id:
            self.root.after_cancel(self.after_id)
            self.after_id = None
        if self.runner:
            self.runner.stop()
            if self.runner.started:
                self.runner.thread.join(timeout=1)
        self.runner = Runner(self.engine, self.cfg, self.agents, self.tags)
        self.finished = False
        self.event = None
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.stand.configure(height=max(60, 30 * len(self.runner.seats) + 6))
        self.advance()
        if self.playing:
            self.schedule()

    def toggle_play(self):
        self.playing = not self.playing
        self.play_btn.config(text="\u275a\u275a  Pause" if self.playing else "\u25b6  Play")
        if self.playing:
            self.schedule()
        elif self.after_id:
            self.root.after_cancel(self.after_id)
            self.after_id = None

    def step_once(self):
        if self.playing:
            self.toggle_play()
        self.advance()

    def delay(self):
        base = int(1600 / (self.speed.get() ** 1.3)) + 20
        return base * 3 if self.event and self.event["slow"] else base

    def schedule(self):
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self.after_id = self.root.after(self.delay(), self.tick)

    def tick(self):
        self.after_id = None
        if not self.playing or self.finished:
            return
        self.advance()
        if not self.finished:
            self.schedule()

    def advance(self):
        if self.finished:
            return
        r = self.runner
        kind, data = r.fetch()
        if kind == "event":
            self.event = data
        elif kind == "done":
            self.finished = True
            who = r.game.players[0].name if r.game.players else "Nobody"
            self.event = {"message": f"{nice_name(who)} wins the game!", "phase": "Game over",
                          "hand": r.hand, "acting": None, "reveal": False,
                          "winners": [who], "slow": False}
        else:
            self.finished = True
            self.event = {"message": "The game raised an error (see log)", "phase": "Error",
                          "hand": r.hand, "acting": None, "reveal": False,
                          "winners": [], "slow": False}
            self.log_line(data, "bust")
        self.log_event(self.event)
        self.redraw()

    # -- log --------------------------------------------------------------------
    def log_line(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def log_event(self, ev):
        m = ev["message"]
        low = m.lower()
        if m.startswith("Hand "):
            tag = "hand"
        elif "wins" in low or "gets back" in low:
            tag = "win"
        elif low.startswith("busted"):
            tag = "bust"
        elif "board card" in low:
            tag = "street"
        elif ": fold" in low:
            tag = "fold"
        elif ": raise" in low or ": all in" in low:
            tag = "raise"
        elif low.startswith("blinds") or low.startswith("cards dealt") or ": check" in low:
            tag = "muted"
        else:
            tag = None
        self.log_line(nice_name(m), tag)

    # -- drawing helpers --------------------------------------------------------
    def fp(self, px, weight="normal"):
        """Font from a pixel size, scaled with the window."""
        return (FAMILY, -max(8, int(px * self.s)), weight)

    def rrect(self, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
               x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def pill(self, cx, cy, w, h, text, bg, fg, px=11):
        self.rrect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, h / 2, fill=bg, outline="")
        self.canvas.create_text(cx, cy, text=text, fill=fg, font=self.fp(px, "bold"))

    def redraw(self):
        self.draw_standings()
        c = self.canvas
        c.delete("all")
        cw, ch = c.winfo_width(), c.winfo_height()
        if cw < 50 or ch < 50:
            return
        self.s = max(0.7, min(cw / 940, ch / 640, 1.4))
        s = self.s
        cx, cy = cw / 2, ch * 0.50
        tw, th = cw * 0.76, ch * 0.58

        # table: rail + radial felt gradient
        c.create_oval(cx - tw / 2 - 14 * s, cy - th / 2 - 14 * s, cx + tw / 2 + 14 * s, cy + th / 2 + 14 * s,
                      fill="#1b222c", outline="#2d3644", width=2)
        steps = 14
        for i in range(steps):
            t = i / (steps - 1)
            k = 1 - 0.62 * t
            c.create_oval(cx - tw / 2 * k, cy - th / 2 * k, cx + tw / 2 * k, cy + th / 2 * k,
                          fill=mix("#0a3326", "#1b6a50", t), outline="")
        c.create_oval(cx - tw / 2 + 12 * s, cy - th / 2 + 12 * s, cx + tw / 2 - 12 * s, cy + th / 2 - 12 * s,
                      outline="#2a8a68", width=1)

        ev, r = self.event, self.runner
        if not ev:
            return
        g = r.game

        # centre: phase, pot, board, message
        self.pill(cx, cy - 104 * s, 150 * s, 22 * s, f"HAND {ev['hand']}  \u00b7  {ev['phase'].upper()}",
                  "#082a1f", "#7ee2b8", 11)
        c.create_text(cx, cy - 78 * s, text="POT", fill="#7ee2b8", font=self.fp(11, "bold"))
        c.create_text(cx, cy - 53 * s, text=f"{g.pot:,}", fill="white", font=self.fp(32, "bold"))

        bw_, bh_, gap = 54 * s, 77 * s, 8 * s
        x_start = cx - (5 * bw_ + 4 * gap) / 2
        for i in range(5):
            x = x_start + i * (bw_ + gap)
            y = cy - 16 * s
            if i < min(len(g.river), r.shown):
                self.draw_card(x, y, g.river[i], True, bw_, bh_)
            else:
                self.rrect(x, y, x + bw_, y + bh_, 8 * s, fill=mix("#0a3326", "#1b6a50", 0.55),
                           outline="#2a8a68", dash=(3, 3))

        msg = nice_name(ev["message"])
        tid = c.create_text(cx, ch - 30 * s, text=msg, fill="#ffe9a8", font=self.fp(14, "bold"),
                            width=int(520 * s), justify="center")
        bb = c.bbox(tid)
        rid = self.rrect(bb[0] - 14 * s, bb[1] - 6 * s, bb[2] + 14 * s, bb[3] + 6 * s, 14 * s,
                         fill="#06201a", outline="#1c5a45")
        c.tag_lower(rid, tid)

        # seats
        roles = {}
        pl = g.players
        if len(pl) >= 2 and ev["phase"] != "Game over":
            if len(pl) == 2:
                roles[pl[0].name] = ["D", "SB"]
                roles[pl[1].name] = ["BB"]
            else:
                roles[pl[0].name] = ["D"]
                roles[pl[1].name] = ["SB"]
                roles[pl[2].name] = ["BB"]

        n = max(len(r.seats), 1)
        for idx, p in enumerate(r.seats):
            ang = math.pi / 2 + idx * 2 * math.pi / n
            sx, sy = cx + (tw / 2) * math.cos(ang), cy + (th / 2) * math.sin(ang)
            if p in g.players and p.totalBet and ev["phase"] not in ("Showdown", "Game over"):
                self.draw_bet(*self.chip_pos(sx, sy, cx, cy), p.totalBet)
            self.draw_seat(sx, sy, p, ev, roles.get(p.name, []), idx)

    def chip_pos(self, sx, sy, cx, cy):
        """Walk from a seat toward the table centre until clear of the seat box and its cards."""
        s = self.s
        dx, dy = cx - sx, cy - sy
        d = math.hypot(dx, dy) or 1
        dx, dy = dx / d, dy / d
        hw, top, bot = 129 * s, 102 * s, 62 * s
        t = 0
        while t < d and abs(t * dx) < hw and -top < t * dy < bot:
            t += 2
        return sx + dx * t, sy + dy * t

    def draw_bet(self, x, y, amount):
        c, s = self.canvas, self.s
        text = f"{amount:,}"
        w = (30 + 8 * len(text)) * s
        self.rrect(x - w / 2, y - 11 * s, x + w / 2, y + 11 * s, 11 * s, fill="#2e2406", outline="#7a5f12")
        c.create_oval(x - w / 2 + 5 * s, y - 6 * s, x - w / 2 + 17 * s, y + 6 * s, fill=C["gold"], outline="#a67c00")
        c.create_text(x + 6 * s, y, text=text, fill="#f4d97a", font=self.fp(12, "bold"))

    def status_for(self, p, ev, out):
        """(text, bg, fg) for the status pill of a seat."""
        if out:
            return "Out", "#30363d", C["muted"]
        shows = ev["reveal"] and not p.folded
        if p.name in ev["winners"]:
            label = "Winner" + (f" \u00b7 {hand_name(p)}" if shows and hand_name(p) else "")
            return label, "#10321a", C["accent_hi"]
        if shows and hand_name(p):
            return hand_name(p), "#2a1f47", C["purple"]
        if p.folded:
            return "Folded", "#30363d", C["muted"]
        text = self.runner.last.get(p.name, "")
        low = text.lower()
        if not text:
            return "", None, None
        if low.startswith("all in") or "(all in)" in low:
            return text, "#4a1512", C["red"]
        if low.startswith("check"):
            return text, "#13294b", C["blue"]
        if low.startswith("call"):
            return text, "#10321a", C["accent_hi"]
        if low.startswith("raise"):
            return text, "#3d2e0a", C["gold"]
        return text, "#30363d", C["text"]

    def draw_seat(self, x, y, p, ev, role_tags, idx):
        c, s = self.canvas, self.s
        g = self.runner.game
        out = p not in g.players
        bw, bh = 190 * s, 90 * s
        x0, y0 = x - bw / 2, y - bh / 2
        dim = out or p.folded
        winner = p.name in ev["winners"]
        acting = ev["acting"] == p.name and not winner

        self.rrect(x0 + 2 * s, y0 + 5 * s, x0 + bw + 2 * s, y0 + bh + 5 * s, 14 * s, fill="#051a13", outline="")
        if acting:
            self.rrect(x0 - 4 * s, y0 - 4 * s, x0 + bw + 4 * s, y0 + bh + 4 * s, 17 * s,
                       fill="", outline=C["gold"], width=3)
        fill = "#161b22" if dim else ("#10301d" if winner else "#1b2431")
        outline = C["accent_hi"] if winner else ("#262c34" if dim else "#34404f")
        self.rrect(x0, y0, x0 + bw, y0 + bh, 14 * s, fill=fill, outline=outline, width=3 if winner else 1)

        # avatar
        acol = "#4a525c" if dim else AVATAR[idx % len(AVATAR)]
        ax, ay, ar = x0 + 28 * s, y0 + 38 * s, 17 * s
        c.create_oval(ax - ar, ay - ar, ax + ar, ay + ar, fill=acol, outline="")
        digits = "".join(ch for ch in p.name if ch.isdigit()) or p.name[:1].upper()
        c.create_text(ax, ay, text=digits, fill="#0d1117", font=self.fp(16, "bold"))

        # name + chips + agent tag
        c.create_text(x0 + 54 * s, y0 + 29 * s, anchor="w", text=nice_name(p.name),
                      fill=C["muted"] if dim else C["text"], font=self.fp(14, "bold"))
        c.create_text(x0 + 54 * s, y0 + 50 * s, anchor="w", text=f"{p.chipcount:,}",
                      fill="#6e7681" if dim else C["gold"], font=self.fp(15, "bold"))
        tag_text, is_bot = self.runner.tags.get(p.name, ("", False))
        c.create_text(x0 + bw - 12 * s, y0 + 50 * s, anchor="e", text=tag_text[:10].upper(),
                      fill="#6e7681" if dim else (C["blue"] if is_bot else C["muted"]),
                      font=self.fp(10, "bold"))

        # role tags (top right)
        rx = x0 + bw - 10 * s
        for tag in reversed(role_tags):
            w = (22 if tag == "D" else 28) * s
            bgc, fgc = {"D": ("#f0f6fc", "#0d1117"), "SB": ("#1f6feb", "white"), "BB": ("#d9730d", "white")}[tag]
            self.pill(rx - w / 2, y0 + 18 * s, w, 17 * s, tag, bgc, fgc, 10)
            rx -= w + 4 * s

        # status pill
        text, pbg, pfg = self.status_for(p, ev, out)
        if text:
            self.pill(x0 + bw / 2, y0 + bh - 14 * s, bw - 24 * s, 19 * s, text, pbg, pfg, 11)

        # hole cards peeking over the top edge
        if out or not p.hand:
            return
        shows = ev["reveal"] and not p.folded
        face_up = self.show_cards or shows
        cw_, ch_, gap = 36 * s, 50 * s, 5 * s
        start = x - (2 * cw_ + gap) / 2
        for i, card in enumerate(p.hand):
            self.draw_card(start + i * (cw_ + gap), y0 - ch_ + 8 * s, card, face_up, cw_, ch_, dim=p.folded)

    def draw_card(self, x, y, card, face_up, w, h, dim=False):
        c = self.canvas
        r = max(3, w * 0.13)
        self.rrect(x + 1, y + 3, x + w + 1, y + h + 3, r, fill="#041510", outline="")
        if not face_up:
            self.rrect(x, y, x + w, y + h, r, fill="#1d3557", outline="#e6edf3", width=1)
            self.rrect(x + w * 0.12, y + h * 0.09, x + w * 0.88, y + h * 0.91, r * 0.6,
                       fill="#264a7a", outline="#4a7bb5")
            c.create_text(x + w / 2, y + h / 2, text="\u2666", fill="#7aa5d8", font=(FAMILY, -int(h * 0.3)))
            return
        self.rrect(x, y, x + w, y + h, r, fill="#c9ced6" if dim else "#f6f7f9", outline="#aeb4bd")
        red = card.symbol in ("Hearts", "Diamonds")
        col = SUIT_DIM if dim else (SUIT_RED if red else SUIT_BLACK)
        rank = RANK_SHORT.get(card.number, card.number)
        c.create_text(x + w * 0.12, y + h * 0.07, anchor="nw", text=rank, fill=col,
                      font=(FAMILY, -int(h * 0.30), "bold"))
        c.create_text(x + w / 2, y + h * 0.69, text=SUIT_SYMBOL[card.symbol], fill=col,
                      font=(FAMILY, -int(h * 0.42)))

    def draw_standings(self):
        sc = self.stand
        sc.delete("all")
        r = self.runner
        if not r:
            return
        g = r.game
        if self.cfg["reset"]:
            hands = max(r.hands_done, 1)
            bb = g.bigBlind
            self.stand_title.config(text=f"RESULTS \u00b7 BB / 100 HANDS \u00b7 {r.hands_done} PLAYED")
            vals = {p.name: 100 * r.profit.get(p.name, 0) / bb / hands for p in r.seats}
            scale = max(5.0, max(abs(v) for v in vals.values()))
            rows = sorted(enumerate(r.seats), key=lambda t: -vals[t[1].name])
            for row, (idx, p) in enumerate(rows):
                y = 16 + row * 30
                col = AVATAR[idx % len(AVATAR)]
                v = vals[p.name]
                sc.create_oval(2, y - 8, 18, y + 8, fill=col, outline="")
                sc.create_text(78, y, anchor="e", text=nice_name(p.name), fill=C["text"], font=(FAMILY, 10, "bold"))
                sc.create_rectangle(88, y - 4, 212, y + 4, fill="#21262d", outline="")
                half = 62 * abs(v) / scale
                if half > 0.5:
                    if v >= 0:
                        sc.create_rectangle(150, y - 4, 150 + half, y + 4, fill=C["accent_hi"], outline="")
                    else:
                        sc.create_rectangle(150 - half, y - 4, 150, y + 4, fill=C["red"], outline="")
                sc.create_line(150, y - 7, 150, y + 7, fill="#6e7681")
                sc.create_text(284, y, anchor="e", text=f"{v:+.1f}",
                               fill=C["accent_hi"] if v >= 0 else C["red"], font=(FAMILY, 10, "bold"))
            return

        self.stand_title.config(text="STANDINGS")
        total = max(sum(p.chipcount for p in r.seats) + g.pot, 1)
        rows = sorted(enumerate(r.seats), key=lambda t: -t[1].chipcount)
        for row, (idx, p) in enumerate(rows):
            y = 16 + row * 30
            out = p not in g.players
            col = "#4a525c" if out else AVATAR[idx % len(AVATAR)]
            sc.create_oval(2, y - 8, 18, y + 8, fill=col, outline="")
            sc.create_text(78, y, anchor="e", text=nice_name(p.name), fill=C["muted"] if out else C["text"],
                           font=(FAMILY, 10, "bold"))
            sc.create_rectangle(88, y - 4, 212, y + 4, fill="#21262d", outline="")
            wbar = 124 * p.chipcount / total
            if wbar > 0.5:
                sc.create_rectangle(88, y - 4, 88 + wbar, y + 4, fill=col, outline="")
            sc.create_text(284, y, anchor="e", text=f"{p.chipcount:,}",
                           fill=C["muted"] if out else C["gold"], font=(FAMILY, 10, "bold"))


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "PokerV3.py")
    engine = load_engine(path)
    root = tk.Tk()
    App(root, engine, path)
    root.mainloop()