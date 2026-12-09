"""Connect 4 game engine with built-in Browser UI and CLI modes."""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import random
import socket
import sys
import threading
from urllib.parse import urlparse
import uuid
import webbrowser

ROWS = 6
COLS = 7
CONNECT = 4

EMPTY = 0
PLAYER_1 = 1  # Red (X)
PLAYER_2 = 2  # Yellow (O)

# Search columns from center outward to maximize alpha-beta pruning.
COLUMN_ORDER = (3, 2, 4, 1, 5, 0, 6)

MODE_BOT = "bot"
MODE_P2P = "p2p"
MODES = (MODE_BOT, MODE_P2P)

STATUS_PLAYING = "playing"
STATUS_WON = "won"
STATUS_DRAW = "draw"

# Bits per column (top extra bit acts as a sentinel against overflow).
H = ROWS + 1
_SHIFTS = (1, H, H - 1, H + 1)

WIN_SCORE = 1_000_000
INF = 10**9
WINDOW_WEIGHTS = (0, 1, 6, 30, 0)
CENTER_BONUS = 3

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Connect 4 — Web Edition</title>
  <style>
    :root {
      --bg: #0f172a;
      --panel: #1e293b;
      --board: #2563eb;
      --board-dark: #1d4ed8;
      --empty: #0b1220;
      --p1: #ef4444;
      --p2: #facc15;
      --text: #f8fafc;
      --muted: #94a3b8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: system-ui, -apple-system, sans-serif;
      background: radial-gradient(circle at top, #1e293b, var(--bg));
      color: var(--text);
      display: flex;
      justify-content: center;
      align-items: center;
      padding: 20px;
    }
    .app {
      width: 100%;
      max-width: 560px;
      background: var(--panel);
      border-radius: 18px;
      padding: 24px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45);
    }
    h1 {
      margin: 0 0 16px;
      text-align: center;
      font-size: 1.7rem;
      letter-spacing: 0.5px;
    }
    .controls {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 10px;
      margin-bottom: 16px;
    }
    select, button {
      background: #0f172a;
      color: var(--text);
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 10px 12px;
      font-size: 0.95rem;
      cursor: pointer;
    }
    button.primary {
      background: #2563eb;
      border-color: #3b82f6;
      font-weight: 600;
    }
    button.primary:hover { background: #1d4ed8; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .status {
      text-align: center;
      font-weight: 600;
      font-size: 1.05rem;
      padding: 10px;
      border-radius: 10px;
      background: #0f172a;
      margin-bottom: 16px;
    }
    .board {
      background: linear-gradient(180deg, var(--board), var(--board-dark));
      padding: 12px;
      border-radius: 16px;
      display: grid;
      grid-template-columns: repeat(7, 1fr);
      gap: 10px;
      box-shadow: inset 0 4px 12px rgba(0, 0, 0, 0.35);
    }
    .cell {
      aspect-ratio: 1;
      border-radius: 50%;
      background: var(--empty);
      cursor: pointer;
      transition: transform 0.15s ease, box-shadow 0.15s ease;
      box-shadow: inset 0 4px 8px rgba(0, 0, 0, 0.65);
    }
    .cell:hover { transform: scale(1.05); }
    .cell.p1 {
      background: radial-gradient(circle at 30% 30%, #fca5a5, var(--p1));
      box-shadow: 0 3px 8px rgba(239, 68, 68, 0.5);
    }
    .cell.p2 {
      background: radial-gradient(circle at 30% 30%, #fef08a, var(--p2));
      box-shadow: 0 3px 8px rgba(250, 204, 21, 0.5);
    }
    .cell.win {
      outline: 4px solid #22c55e;
      transform: scale(1.07);
    }
    .footer {
      margin-top: 14px;
      text-align: center;
      color: var(--muted);
      font-size: 0.85rem;
    }
  </style>
</head>
<body>
  <div class="app">
    <h1>Connect 4</h1>
    <div class="controls">
      <select id="mode">
        <option value="bot">Mode: vs Bot (AI)</option>
        <option value="p2p">Mode: 2 Players (P2P)</option>
      </select>
      <select id="difficulty">
        <option value="easy">Difficulty: Easy</option>
        <option value="medium" selected>Difficulty: Medium</option>
        <option value="hard">Difficulty: Hard</option>
      </select>
      <select id="order">
        <option value="true" selected>Order: Human First (Red)</option>
        <option value="false">Order: Bot First (Red)</option>
      </select>
      <div style="display:flex; gap:8px;">
        <button id="newBtn" class="primary" style="flex:1;">New Game</button>
        <button id="undoBtn">Undo</button>
      </div>
    </div>
    <div id="status" class="status">Loading game...</div>
    <div id="board" class="board"></div>
    <div class="footer">Click any column to drop a disc</div>
  </div>
  <script>
    let gameId = null;
    let busy = false;

    async function api(path, body = null) {
      const opts = body
        ? { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body) }
        : { method: "GET" };
      const res = await fetch(path, opts);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Request failed");
      return data;
    }

    function render(state) {
      const boardEl = document.getElementById("board");
      const statusEl = document.getElementById("status");
      const undoBtn = document.getElementById("undoBtn");
      undoBtn.disabled = !state.can_undo || busy;

      if (state.status === "won") {
        const who = state.winner === 1 ? "Red (P1)" : "Yellow (P2)";
        statusEl.textContent = who + " Wins!";
      } else if (state.status === "draw") {
        statusEl.textContent = "Game Ended in a Draw!";
      } else {
        const turn = state.current_player === 1 ? "Red (P1)" : "Yellow (P2)";
        statusEl.textContent = "Turn: " + turn;
      }

      const winSet = new Set(
        state.winning_cells.map(([r, c]) => r + "," + c)
      );
      boardEl.innerHTML = "";
      for (let r = 0; r < 6; r++) {
        for (let c = 0; c < 7; c++) {
          const cell = document.createElement("div");
          cell.className = "cell";
          const val = state.grid[r][c];
          if (val === 1) cell.classList.add("p1");
          if (val === 2) cell.classList.add("p2");
          if (winSet.has(r + "," + c)) cell.classList.add("win");
          cell.onclick = () => playMove(c);
          boardEl.appendChild(cell);
        }
      }
    }

    async function startNewGame() {
      busy = true;
      try {
        const mode = document.getElementById("mode").value;
        const difficulty = document.getElementById("difficulty").value;
        const humanFirst = document.getElementById("order").value === "true";
        document.getElementById("difficulty").disabled = mode === "p2p";
        document.getElementById("order").disabled = mode === "p2p";
        const state = await api("/api/games", {
          mode,
          difficulty,
          human_first: humanFirst
        });
        gameId = state.id;
        render(state);
      } catch (err) {
        document.getElementById("status").textContent = err.message;
      } finally {
        busy = false;
      }
    }

    async function playMove(col) {
      if (!gameId || busy) return;
      busy = true;
      try {
        const state = await api(`/api/games/${gameId}/move`, { col });
        render(state);
      } catch (err) {
        document.getElementById("status").textContent = err.message;
      } finally {
        busy = false;
      }
    }

    async function undoMove() {
      if (!gameId || busy) return;
      busy = true;
      try {
        const state = await api(`/api/games/${gameId}/undo`, {});
        render(state);
      } catch (err) {
        document.getElementById("status").textContent = err.message;
      } finally {
        busy = false;
      }
    }

    document.getElementById("newBtn").onclick = startNewGame;
    document.getElementById("undoBtn").onclick = undoMove;
    document.getElementById("mode").onchange = startNewGame;
    startNewGame();
  </script>
</body>
</html>
"""


class Connect4Error(ValueError):
    """Raised when a game rule is violated or input is invalid."""


def _has_four(bits: int) -> bool:
    """Return True if the bitboard contains four connected pieces."""
    for shift in _SHIFTS:
        pair = bits & (bits >> shift)
        if pair & (pair >> (2 * shift)):
            return True
    return False


class Board:
    """6x7 Connect 4 bitboard with move history and undo support."""

    __slots__ = ("_bits", "_heights", "_moves")

    def __init__(self) -> None:
        self._bits = [0, 0]
        self._heights = [col * H for col in range(COLS)]
        self._moves: list[int] = []

    @classmethod
    def from_moves(cls, moves: list[int] | tuple[int, ...]) -> Board:
        """Build a board state from a sequence of column indices."""
        board = cls()
        for col in moves:
            board.drop(col)
        return board

    def copy(self) -> Board:
        """Return a shallow clone of the current board state."""
        clone = Board()
        clone._bits = self._bits[:]
        clone._heights = self._heights[:]
        clone._moves = self._moves[:]
        return clone

    @property
    def moves(self) -> tuple[int, ...]:
        """Return the tuple of played column indices."""
        return tuple(self._moves)

    @property
    def move_count(self) -> int:
        """Return total number of moves played so far."""
        return len(self._moves)

    @property
    def current_player(self) -> int:
        """Return the player ID (1 or 2) whose turn is next."""
        return PLAYER_1 if len(self._moves) % 2 == 0 else PLAYER_2

    def bitboard(self, player: int) -> int:
        """Return the raw integer bitboard for the specified player."""
        return self._bits[player - 1]

    def column_height(self, col: int) -> int:
        """Return the number of pieces currently in the given column."""
        return self._heights[col] - col * H

    def can_play(self, col: int) -> bool:
        """Return True if column index is valid and not full."""
        return 0 <= col < COLS and self.column_height(col) < ROWS

    def valid_columns(self) -> list[int]:
        """Return a list of all playable column indices."""
        return [col for col in range(COLS) if self.can_play(col)]

    def is_full(self) -> bool:
        """Return True if all cells on the board are occupied."""
        return len(self._moves) == ROWS * COLS

    @property
    def winner(self) -> int | None:
        """Return winning player ID (1 or 2), or None if no winner yet."""
        if not self._moves:
            return None
        idx = (len(self._moves) - 1) & 1
        return idx + 1 if _has_four(self._bits[idx]) else None

    def drop(self, col: int) -> int:
        """Drop current player's piece into col and return landing row."""
        is_valid_int = isinstance(col, int) and not isinstance(col, bool)
        if not is_valid_int or not 0 <= col < COLS:
            raise Connect4Error(
                f"Column index must be an integer between 0 and {COLS - 1}."
            )
        if self.column_height(col) >= ROWS:
            raise Connect4Error("This column is full.")

        row = self.column_height(col)
        self._bits[len(self._moves) & 1] ^= 1 << self._heights[col]
        self._heights[col] += 1
        self._moves.append(col)
        return row

    def undo(self) -> int:
        """Revert the last move and return its column index."""
        if not self._moves:
            raise Connect4Error("No moves available to undo.")
        col = self._moves.pop()
        self._heights[col] -= 1
        self._bits[len(self._moves) & 1] ^= 1 << self._heights[col]
        return col

    def grid(self) -> list[list[int]]:
        """Return the board as a 6x7 matrix (row 0 is the top row)."""
        rows = [[EMPTY] * COLS for _ in range(ROWS)]
        for col in range(COLS):
            for row in range(ROWS):
                bit = 1 << (col * H + row)
                if self._bits[0] & bit:
                    rows[ROWS - 1 - row][col] = PLAYER_1
                elif self._bits[1] & bit:
                    rows[ROWS - 1 - row][col] = PLAYER_2
        return rows

    def winning_cells(self) -> list[tuple[int, int]]:
        """Return sorted (row, col) coordinates of all winning lines."""
        winner = self.winner
        if winner is None:
            return []
        grid = self.grid()
        cells: set[tuple[int, int]] = set()
        for row in range(ROWS):
            for col in range(COLS):
                if grid[row][col] != winner:
                    continue
                for d_row, d_col in ((0, 1), (1, 0), (1, 1), (1, -1)):
                    line = [
                        (row + k * d_row, col + k * d_col)
                        for k in range(CONNECT)
                    ]
                    if all(
                        0 <= r < ROWS
                        and 0 <= c < COLS
                        and grid[r][c] == winner
                        for r, c in line
                    ):
                        cells.update(line)
        return sorted(cells)

    def __str__(self) -> str:
        """Return a human-readable ASCII representation of the board."""
        symbols = {EMPTY: ".", PLAYER_1: "X", PLAYER_2: "O"}
        lines = [" ".join(symbols[val] for val in row) for row in self.grid()]
        lines.append(" ".join(str(col + 1) for col in range(COLS)))
        return "\n".join(lines)


def _build_windows() -> tuple[int, ...]:
    """Precompute bitmasks for all 69 possible four-in-a-row windows."""
    windows = []
    for col in range(COLS):
        for row in range(ROWS):
            for d_col, d_row in ((1, 0), (0, 1), (1, 1), (1, -1)):
                end_col = col + (CONNECT - 1) * d_col
                end_row = row + (CONNECT - 1) * d_row
                if 0 <= end_col < COLS and 0 <= end_row < ROWS:
                    mask = 0
                    for step in range(CONNECT):
                        bit_idx = (col + step * d_col) * H + (
                            row + step * d_row
                        )
                        mask |= 1 << bit_idx
                    windows.append(mask)
    return tuple(windows)


WINDOWS = _build_windows()
CENTER_MASK = sum(1 << ((COLS // 2) * H + row) for row in range(ROWS))


def evaluate(board: Board) -> int:
    """Evaluate board position heuristically for the current player."""
    me_id = board.current_player
    me_bits = board.bitboard(me_id)
    opp_bits = board.bitboard(PLAYER_2 if me_id == PLAYER_1 else PLAYER_1)
    score = 0

    for window in WINDOWS:
        mine = (me_bits & window).bit_count()
        theirs = (opp_bits & window).bit_count()
        if mine and theirs:
            continue
        if mine:
            score += WINDOW_WEIGHTS[mine]
        elif theirs:
            score -= WINDOW_WEIGHTS[theirs]

    center_diff = (me_bits & CENTER_MASK).bit_count() - (
        opp_bits & CENTER_MASK
    ).bit_count()
    score += CENTER_BONUS * center_diff
    return score


def _negamax(board: Board, depth: int, alpha: int, beta: int) -> int:
    """Return minimax score with alpha-beta pruning for current player."""
    if board.winner is not None:
        return -(WIN_SCORE + depth)
    if board.is_full():
        return 0
    if depth == 0:
        return evaluate(board)

    best = -INF
    for col in COLUMN_ORDER:
        if not board.can_play(col):
            continue
        board.drop(col)
        score = -_negamax(board, depth - 1, -beta, -alpha)
        board.undo()
        if score > best:
            best = score
        if best > alpha:
            alpha = best
        if alpha >= beta:
            break
    return best


@dataclass(frozen=True)
class Level:
    """Difficulty configuration with search depth and blunder chance."""

    depth: int
    blunder_rate: float


LEVELS: dict[str, Level] = {
    "easy": Level(depth=2, blunder_rate=0.30),
    "medium": Level(depth=4, blunder_rate=0.0),
    "hard": Level(depth=6, blunder_rate=0.0),
}


class Bot:
    """AI opponent using Negamax search with alpha-beta pruning."""

    def __init__(
        self, difficulty: str = "medium", rng: random.Random | None = None
    ) -> None:
        if difficulty not in LEVELS:
            raise Connect4Error(
                "Difficulty must be 'easy', 'medium', or 'hard'."
            )
        self.difficulty = difficulty
        self._level = LEVELS[difficulty]
        self._rng = rng or random.Random()

    def choose_move(self, board: Board) -> int:
        """Select a column index for the given board without mutating it."""
        if board.winner is not None or board.is_full():
            raise Connect4Error("No valid moves available for the bot.")

        valid = board.valid_columns()
        if (
            self._level.blunder_rate
            and self._rng.random() < self._level.blunder_rate
        ):
            return self._rng.choice(valid)

        work = board.copy()
        best_col = valid[0]
        best_score = -INF
        alpha = -INF

        for col in COLUMN_ORDER:
            if not work.can_play(col):
                continue
            work.drop(col)
            score = -_negamax(work, self._level.depth - 1, -INF, -alpha)
            work.undo()
            if score > best_score:
                best_score, best_col = score, col
                alpha = max(alpha, score)
        return best_col


class Game:
    """Manage a single Connect 4 game session in Bot or P2P mode."""

    def __init__(
        self,
        mode: str = MODE_BOT,
        difficulty: str = "medium",
        human_first: bool = True,
        rng: random.Random | None = None,
    ) -> None:
        if mode not in MODES:
            raise Connect4Error("Mode must be 'bot' or 'p2p'.")
        if not isinstance(human_first, bool):
            raise Connect4Error("'human_first' must be a boolean.")

        self.mode = mode
        self.board = Board()
        self.last_moves: list[dict[str, int | str]] = []
        self._lock = threading.RLock()

        if mode == MODE_BOT:
            self.bot: Bot | None = Bot(difficulty, rng)
            self.difficulty: str | None = difficulty
            self.human_player: int | None = (
                PLAYER_1 if human_first else PLAYER_2
            )
            self.bot_player: int | None = (
                PLAYER_2 if human_first else PLAYER_1
            )
            if not human_first:
                self.last_moves = [self._bot_move()]
        else:
            self.bot = None
            self.difficulty = None
            self.human_player = None
            self.bot_player = None

    @property
    def status(self) -> str:
        """Return current game status ('playing', 'won', or 'draw')."""
        if self.board.winner is not None:
            return STATUS_WON
        if self.board.is_full():
            return STATUS_DRAW
        return STATUS_PLAYING

    @property
    def can_undo(self) -> bool:
        """Return True if at least one user turn can be reverted."""
        count = self.board.move_count
        if self.mode == MODE_P2P:
            return count > 0
        first_human_index = 0 if self.human_player == PLAYER_1 else 1
        return count > first_human_index

    def play(self, col: int) -> list[dict[str, int | str]]:
        """Execute a player move and trigger bot reply if in bot mode."""
        with self._lock:
            if self.status != STATUS_PLAYING:
                raise Connect4Error("Game is over. Start a new game.")
            if (
                self.mode == MODE_BOT
                and self.board.current_player != self.human_player
            ):
                raise Connect4Error("It is currently the bot's turn.")

            actor = "human" if self.mode == MODE_BOT else "player"
            moves = [self._apply(col, actor)]
            if self.mode == MODE_BOT and self.status == STATUS_PLAYING:
                moves.append(self._bot_move())
            self.last_moves = moves
            return moves

    def undo(self) -> None:
        """Revert the previous move (and bot reply if playing vs bot)."""
        with self._lock:
            if not self.can_undo:
                raise Connect4Error("No moves available to undo.")
            self.board.undo()
            if self.mode == MODE_BOT:
                while self.board.current_player != self.human_player:
                    self.board.undo()
            self.last_moves = []

    def to_dict(self) -> dict[str, object]:
        """Serialize the current game state into a JSON-ready dictionary."""
        with self._lock:
            return {
                "mode": self.mode,
                "difficulty": self.difficulty,
                "human_player": self.human_player,
                "bot_player": self.bot_player,
                "current_player": self.board.current_player,
                "status": self.status,
                "winner": self.board.winner,
                "winning_cells": [
                    list(cell) for cell in self.board.winning_cells()
                ],
                "grid": self.board.grid(),
                "valid_columns": self.board.valid_columns(),
                "move_count": self.board.move_count,
                "can_undo": self.can_undo,
                "last_moves": list(self.last_moves),
            }

    def _apply(self, col: int, actor: str) -> dict[str, int | str]:
        """Apply a single column drop and return move metadata."""
        player = self.board.current_player
        row = self.board.drop(col)
        return {
            "player": player,
            "col": col,
            "row": ROWS - 1 - row,
            "by": actor,
        }

    def _bot_move(self) -> dict[str, int | str]:
        """Compute and apply the bot's chosen move."""
        assert self.bot is not None
        return self._apply(self.bot.choose_move(self.board), "bot")


class GameStore:
    """Thread-safe in-memory storage for active web game sessions."""

    def __init__(self) -> None:
        self._games: dict[str, Game] = {}
        self._lock = threading.Lock()

    def create(self, **kwargs: object) -> tuple[str, Game]:
        """Create, store, and return a new game with a unique ID."""
        game = Game(**kwargs)  # type: ignore[arg-type]
        game_id = uuid.uuid4().hex
        with self._lock:
            self._games[game_id] = game
        return game_id, game

    def get(self, game_id: str) -> Game:
        """Retrieve an existing game by ID or raise Connect4Error."""
        with self._lock:
            game = self._games.get(game_id)
        if game is None:
            raise Connect4Error("Game session not found.")
        return game


class Connect4Handler(BaseHTTPRequestHandler):
    """HTTP request handler serving the browser UI and REST API."""

    store: GameStore = GameStore()

    def do_GET(self) -> None:
        """Serve the single-page web UI or fetch current game state."""
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send_html(HTML_PAGE)
            return
        parts = [part for part in path.split("/") if part]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "games":
            try:
                game = self.store.get(parts[2])
                payload = game.to_dict()
                payload["id"] = parts[2]
                self._send_json(HTTPStatus.OK, payload)
            except Connect4Error as err:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(err)})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    def do_POST(self) -> None:
        """Handle game creation, column drops, and move undo endpoints."""
        parts = [part for part in urlparse(self.path).path.split("/") if part]
        body = self._read_json()
        if body is None:
            return

        try:
            if parts == ["api", "games"]:
                game_id, game = self.store.create(
                    mode=str(body.get("mode", MODE_BOT)),
                    difficulty=str(body.get("difficulty", "medium")),
                    human_first=bool(body.get("human_first", True)),
                )
                payload = game.to_dict()
                payload["id"] = game_id
                self._send_json(HTTPStatus.CREATED, payload)
                return

            if len(parts) == 4 and parts[:2] == ["api", "games"]:
                game = self.store.get(parts[2])
                if parts[3] == "move":
                    col = body.get("col")
                    if not isinstance(col, int) or isinstance(col, bool):
                        raise Connect4Error("Column must be an integer.")
                    game.play(col)
                elif parts[3] == "undo":
                    game.undo()
                else:
                    self._send_json(
                        HTTPStatus.NOT_FOUND, {"error": "Unknown action."}
                    )
                    return
                payload = game.to_dict()
                payload["id"] = parts[2]
                self._send_json(HTTPStatus.OK, payload)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except Connect4Error as err:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(err)})

    def _read_json(self) -> dict[str, object] | None:
        """Parse incoming JSON request body safely."""
        length = int(self.headers.get("Content-Length", "0"))
        if length == 0:
            return {}
        try:
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("JSON object expected.")
            return data
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body."}
            )
            return None

    def _send_html(self, html: str) -> None:
        """Send an HTML response."""
        encoded = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_json(
        self, status: HTTPStatus, payload: dict[str, object]
    ) -> None:
        """Send a JSON response with the given HTTP status."""
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: object) -> None:
        """Suppress noisy default HTTP access logs."""
        return


def _find_free_port(host: str, preferred: int = 8000) -> int:
    """Return preferred port if free, otherwise pick an open local port."""
    for port in range(preferred, preferred + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex((host, port)) != 0:
                return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def launch_browser_game(
    host: str = "127.0.0.1", port: int = 8000, open_tab: bool = True
) -> None:
    """Start the local web server and open Connect 4 in the browser."""
    chosen_port = _find_free_port(host, port)
    server = ThreadingHTTPServer((host, chosen_port), Connect4Handler)
    url = f"http://{host}:{chosen_port}"
    print(f"Connect 4 Browser Server running at {url}")
    print("If browser does not open automatically, copy this link above.")
    print("Press Ctrl+C to stop the server.")
    if open_tab:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


def prompt_game_settings() -> tuple[str, str, bool]:
    """Prompt the user for CLI game mode, difficulty, and turn order."""
    mode_choice = input("Select mode ('bot' or 'p2p') [bot]: ").strip().lower()
    mode = mode_choice if mode_choice in MODES else MODE_BOT

    if mode == MODE_P2P:
        return mode, "medium", True

    diff_choice = (
        input("Difficulty ('easy', 'medium', 'hard') [medium]: ")
        .strip()
        .lower()
    )
    difficulty = diff_choice if diff_choice in LEVELS else "medium"
    first_choice = input("Play first? (y/n) [y]: ").strip().lower()
    human_first = first_choice != "n"
    return mode, difficulty, human_first


def get_column_choice(game: Game) -> int | str:
    """Read a valid column number (1-7) or 'u' to undo from stdin."""
    while True:
        prompt = (
            f"Player {game.board.current_player}, choose column "
            f"(1-{COLS}) or 'u' to undo: "
        )
        raw = input(prompt).strip().lower()
        if raw == "u":
            return "u"
        if raw.isdigit() and 1 <= int(raw) <= COLS:
            return int(raw) - 1
        print(f"Invalid input. Enter a number from 1 to {COLS} or 'u'.")


def run_cli() -> None:
    """Run an interactive Connect 4 match in the terminal."""
    mode, difficulty, human_first = prompt_game_settings()
    game = Game(mode=mode, difficulty=difficulty, human_first=human_first)

    while game.status == STATUS_PLAYING:
        print(f"\n{game.board}\n")
        choice = get_column_choice(game)
        try:
            if choice == "u":
                game.undo()
            else:
                assert isinstance(choice, int)
                game.play(choice)
        except Connect4Error as error:
            print(f"Error: {error}")

    print(f"\n{game.board}\n")
    if game.status == STATUS_WON:
        print(f"Player {game.board.winner} wins!")
    else:
        print("It's a draw!")


def main() -> None:
    """Launch Browser UI by default, or Terminal CLI if '--cli' is passed."""
    if "--cli" in sys.argv:
        run_cli()
    else:
        launch_browser_game()


if __name__ == "__main__":
    main()
