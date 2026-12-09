"""Connect 4 oyunu — orijinal baza versiyası."""

from __future__ import annotations

import json
import random
import threading
import uuid
import webbrowser
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROWS = 6
COLS = 7
CONNECT = 4

EMPTY = 0
PLAYER_1 = 1
PLAYER_2 = 2

COLUMN_ORDER = (3, 2, 4, 1, 5, 0, 6)

MODE_BOT = "bot"
MODE_P2P = "p2p"
MODES = (MODE_BOT, MODE_P2P)

STATUS_PLAYING = "playing"
STATUS_WON = "won"
STATUS_DRAW = "draw"

H = ROWS + 1
_SHIFTS = (1, H, H - 1, H + 1)

WIN_SCORE = 1_000_000
INF = 10**9
WINDOW_WEIGHTS = (0, 1, 6, 30, 0)
CENTER_BONUS = 3


class Connect4Error(ValueError):
    """Oyun qaydalarının pozulması və ya yanlış daxiletmə."""


def _has_four(bits: int) -> bool:
    for shift in _SHIFTS:
        pair = bits & (bits >> shift)
        if pair & (pair >> (2 * shift)):
            return True
    return False


class Board:
    __slots__ = ("_bits", "_heights", "_moves")

    def __init__(self) -> None:
        self._bits = [0, 0]
        self._heights = [col * H for col in range(COLS)]  # hər sütunda növbəti boş bitin indeksi
        self._moves: list[int] = []

    @classmethod
    def from_moves(cls, moves) -> "Board":
        board = cls()
        for col in moves:
            board.drop(col)
        return board

    def copy(self) -> "Board":
        clone = Board()
        clone._bits = self._bits[:]
        clone._heights = self._heights[:]
        clone._moves = self._moves[:]
        return clone

    @property
    def moves(self) -> tuple[int, ...]:
        return tuple(self._moves)

    @property
    def move_count(self) -> int:
        return len(self._moves)

    @property
    def current_player(self) -> int:
        return PLAYER_1 if len(self._moves) % 2 == 0 else PLAYER_2

    def bitboard(self, player: int) -> int:
        return self._bits[player - 1]

    def column_height(self, col: int) -> int:
        return self._heights[col] - col * H

    def can_play(self, col: int) -> bool:
        return 0 <= col < COLS and self.column_height(col) < ROWS

    def valid_columns(self) -> list[int]:
        return [col for col in range(COLS) if self.can_play(col)]

    def is_full(self) -> bool:
        return len(self._moves) == ROWS * COLS

    @property
    def winner(self) -> int | None:
        if not self._moves:
            return None
        idx = (len(self._moves) - 1) & 1
        return idx + 1 if _has_four(self._bits[idx]) else None

    def drop(self, col: int) -> int:
        """Cari oyunçunun daşını ``col`` sütununa atır və daşın düşdüyü sətri (aşağıdan, 0-dan) qaytarır."""
        if not isinstance(col, int) or isinstance(col, bool) or not 0 <= col < COLS:
            raise Connect4Error(f"Sütun indeksi 0–{COLS - 1} aralığında tam ədəd olmalıdır.")
        if self.column_height(col) >= ROWS:
            raise Connect4Error("Bu sütun doludur.")
        row = self.column_height(col)
        self._bits[len(self._moves) & 1] ^= 1 << self._heights[col]
        self._heights[col] += 1
        self._moves.append(col)
        return row

    def undo(self) -> int:
        if not self._moves:
            raise Connect4Error("Geri qaytarmaq üçün gediş yoxdur.")
        col = self._moves.pop()
        self._heights[col] -= 1
        self._bits[len(self._moves) & 1] ^= 1 << self._heights[col]
        return col

    def grid(self) -> list[list[int]]:
        """Lövhəni 6x7 matris kimi qaytarır: ``grid[0]`` ən yuxarı sətirdir; 0 — boş, 1/2 — oyunçu."""
        rows = [[EMPTY] * COLS for _ in range(ROWS)]
        for col in range(COLS):
            for row in range(ROWS):
                bit = 1 << (col * H + row)
                if self._bits[0] & bit:
                    rows[ROWS - 1 - row][col] = PLAYER_1
                elif self._bits[1] & bit:
                    rows[ROWS - 1 - row][col] = PLAYER_2
        return rows

    def __str__(self) -> str:
        symbols = {EMPTY: ".", PLAYER_1: "X", PLAYER_2: "O"}
        lines = [" ".join(symbols[v] for v in row) for row in self.grid()]
        lines.append(" ".join(str(c + 1) for c in range(COLS)))
        return "\n".join(lines)


def _build_windows() -> tuple[int, ...]:
    windows = []
    for col in range(COLS):
        for row in range(ROWS):
            for d_col, d_row in ((1, 0), (0, 1), (1, 1), (1, -1)):
                end_col = col + (CONNECT - 1) * d_col
                end_row = row + (CONNECT - 1) * d_row
                if 0 <= end_col < COLS and 0 <= end_row < ROWS:
                    mask = 0
                    for k in range(CONNECT):
                        mask |= 1 << ((col + k * d_col) * H + (row + k * d_row))
                    windows.append(mask)
    return tuple(windows)


WINDOWS = _build_windows()
CENTER_MASK = sum(1 << ((COLS // 2) * H + row) for row in range(ROWS))


def evaluate(board: Board) -> int:
    """Lövhəni növbəsi gələn oyunçunun nöqteyi-nəzərindən qiymətləndirir (müsbət — yaxşı)."""
    me_id = board.current_player
    me = board.bitboard(me_id)
    opp = board.bitboard(PLAYER_2 if me_id == PLAYER_1 else PLAYER_1)
    score = 0
    for window in WINDOWS:
        mine = (me & window).bit_count()
        theirs = (opp & window).bit_count()
        if mine and theirs:
            continue
        if mine:
            score += WINDOW_WEIGHTS[mine]
        elif theirs:
            score -= WINDOW_WEIGHTS[theirs]
    score += CENTER_BONUS * (
        (me & CENTER_MASK).bit_count() - (opp & CENTER_MASK).bit_count()
    )
    return score


def _negamax(board: Board, depth: int, alpha: int, beta: int) -> int:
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
    depth: int
    blunder_rate: float


LEVELS: dict[str, Level] = {
    "easy": Level(depth=2, blunder_rate=0.30),
    "medium": Level(depth=4, blunder_rate=0.0),
    "hard": Level(depth=6, blunder_rate=0.0),
}


class Bot:
    def __init__(self, difficulty: str = "medium", rng: random.Random | None = None) -> None:
        if difficulty not in LEVELS:
            raise Connect4Error("Çətinlik səviyyəsi 'easy', 'medium' və ya 'hard' olmalıdır.")
        self.difficulty = difficulty
        self._level = LEVELS[difficulty]
        self._rng = rng or random.Random()

    def choose_move(self, board: Board) -> int:
        if board.winner is not None or board.is_full():
            raise Connect4Error("Bot üçün mümkün gediş yoxdur.")

        valid = board.valid_columns()
        blunder = self._level.blunder_rate
        if blunder and self._rng.random() < blunder:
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
    def __init__(
        self,
        mode: str = MODE_BOT,
        difficulty: str = "medium",
        human_first: bool = True,
        rng: random.Random | None = None,
    ) -> None:
        if mode not in MODES:
            raise Connect4Error("Rejim 'bot' və ya 'p2p' olmalıdır.")
        if not isinstance(human_first, bool):
            raise Connect4Error("'human_first' məntiqi (true/false) dəyər olmalıdır.")

        self.mode = mode
        self.board = Board()
        self.last_moves: list[dict] = []
        self._lock = threading.RLock()

        if mode == MODE_BOT:
            self.bot: Bot | None = Bot(difficulty, rng)
            self.difficulty: str | None = difficulty
            self.human_player: int | None = PLAYER_1 if human_first else PLAYER_2
            self.bot_player: int | None = PLAYER_2 if human_first else PLAYER_1
            if not human_first:
                self.last_moves = [self._bot_move()]
        else:
            self.bot = None
            self.difficulty = None
            self.human_player = None
            self.bot_player = None

    @property
    def status(self) -> str:
        if self.board.winner is not None:
            return STATUS_WON
        if self.board.is_full():
            return STATUS_DRAW
        return STATUS_PLAYING

    @property
    def can_undo(self) -> bool:
        count = self.board.move_count
        if self.mode == MODE_P2P:
            return count > 0
        first_human_index = 0 if self.human_player == PLAYER_1 else 1
        return count > first_human_index

    def play(self, col: int) -> list[dict]:
        """Cari oyunçunun gedişini edir. Botla oyunda botun cavabını da əlavə edib hər iki gedişi qaytarır."""
        with self._lock:
            if self.status != STATUS_PLAYING:
                raise Connect4Error("Oyun bitib. Yeni oyun başladın.")
            if self.mode == MODE_BOT and self.board.current_player != self.human_player:
                raise Connect4Error("İndi botun növbəsidir.")

            moves = [self._apply(col, "human" if self.mode == MODE_BOT else "player")]
            if self.mode == MODE_BOT and self.status == STATUS_PLAYING:
                moves.append(self._bot_move())
            self.last_moves = moves
            return moves

    def undo(self) -> None:
        with self._lock:
            if not self.can_undo:
                raise Connect4Error("Geri qaytarmaq üçün gediş yoxdur.")
            self.board.undo()
            if self.mode == MODE_BOT:
                while self.board.current_player != self.human_player:
                    self.board.undo()
            self.last_moves = []

    def _apply(self, col: int, by: str) -> dict:
        player = self.board.current_player
        row = self.board.drop(col)
        return {"player": player, "col": col, "row": ROWS - 1 - row, "by": by}

    def _bot_move(self) -> dict:
        assert self.bot is not None
        return self._apply(self.bot.choose_move(self.board), "bot")


if __name__ == "__main__":
    game = Game(mode="bot", difficulty="medium", human_first=True)
    while game.status == STATUS_PLAYING:
        print(f"\n{game.board}\n")
        raw = input(f"Player {game.board.current_player}, choose column (1-{COLS}) or 'u': ").strip().lower()
        try:
            if raw == "u":
                game.undo()
            else:
                game.play(int(raw) - 1)
        except (ValueError, Connect4Error) as e:
            print(f"Error: {e}")
    print(f"\n{game.board}\n")
    print(f"Player {game.board.winner} wins!" if game.status == STATUS_WON else "It's a draw!")
