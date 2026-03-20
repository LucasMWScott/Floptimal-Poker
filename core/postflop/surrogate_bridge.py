"""
surrogate_bridge.py
-------------------
Mode B postflop engine: PyTorch neural network that estimates EVs
and action frequencies without running live CFR.

Architecture (to be trained separately):
    Input features (≈80-dim vector):
        - Board texture: flush draws, straight draws, paired, monotone flags
        - Hero hand features: pair, two-pair, set, flush draw, OESD, gutshot
        - SPR (stack-to-pot ratio)
        - Position (one-hot: IP/OOP)
        - Street (one-hot: flop/turn/river)
        - Pot size in BB
        - Action sequence encoding (prior bets as % of pot)
        - Multiway flag + num players

    Output:
        - Action frequencies: [check, bet33, bet50, bet75, bet100, allin, fold, call, raise]
        - EV estimate (single scalar)

Training:
    Trained on TexasSolver solutions across a broad range of spots.
    Labels: action frequency vectors from solver output.
    Loss: KL-divergence on frequencies + MSE on EV.
"""

from __future__ import annotations
from pathlib import Path
from typing import Optional

from .engine_interface import (
    PostflopEngineInterface, PostflopState, PostflopSolution,
)


# Output action labels in the order the model produces them
ACTION_LABELS = [
    "check", "bet33", "bet50", "bet75", "bet100", "allin",
    "fold", "call", "raise2x", "raise3x",
]


class SurrogateBridge(PostflopEngineInterface):
    """
    PyTorch surrogate model for instant EV/frequency estimation.
    Falls back gracefully when model weights are not yet available.
    """

    def __init__(self, model_path: str | Path = "data/models/postflop_ev_net.pt"):
        self.model_path = Path(model_path)
        self.model = None
        self._feature_dim = 80
        self._action_dim = len(ACTION_LABELS)
        self._load_model()

    def get_engine_name(self) -> str:
        return "surrogate"

    def is_available(self) -> bool:
        return self.model is not None

    def _load_model(self) -> None:
        if not self.model_path.exists():
            return
        try:
            import torch
            self.model = torch.load(
                self.model_path,
                map_location="cpu",
                weights_only=True,
            )
            self.model.eval()
        except Exception as e:
            print(f"[SurrogateBridge] Failed to load model: {e}")
            self.model = None

    def solve(self, state: PostflopState) -> PostflopSolution:
        if not self.is_available():
            raise RuntimeError(
                "Surrogate model not loaded. "
                f"Expected weights at: {self.model_path}"
            )
        import torch

        features = self._encode_state(state)
        with torch.no_grad():
            output = self.model(features)

        action_freqs = torch.softmax(output[0, :self._action_dim], dim=0).tolist()
        ev_estimate = float(output[0, self._action_dim])
        confidence = float(torch.max(torch.softmax(output[0, :self._action_dim], dim=0)))

        recommended = sorted(
            [{"action": label, "frequency": round(freq, 3), "ev": None}
             for label, freq in zip(ACTION_LABELS, action_freqs)
             if freq > 0.01],
            key=lambda x: x["frequency"], reverse=True
        )

        hero_action = (state.action_sequence[-1].get("action", "")
                       if state.action_sequence else "")
        hero_freq = next(
            (a["frequency"] for a in recommended if a["action"] == hero_action), 0.0
        )
        hero_ev = ev_estimate * hero_freq
        ev_loss = max(0.0, round(ev_estimate - hero_ev, 3))

        return PostflopSolution(
            hand_id=state.hand_id,
            street=state.street,
            recommended_actions=recommended,
            hero_action_taken=hero_action,
            hero_ev=round(hero_ev, 3),
            optimal_ev=round(ev_estimate, 3),
            ev_loss=ev_loss,
            engine_used=self.get_engine_name(),
            confidence=round(confidence, 3),
        )

    def _encode_state(self, state: PostflopState):
        """
        Encode a PostflopState into the fixed-length feature tensor
        the model expects.

        Feature groups (indices):
            [0-3]    Street one-hot: flop, turn, river, river2
            [4]      SPR (capped at 10)
            [5]      Pot in BB (capped at 200)
            [6]      Hero is IP (1) or OOP (0)
            [7]      Multiway hint (placeholder, always 0 until postflop engine
                     receives num_players from parser)
            [8-27]   Board texture (flush/straight draws, paired, etc.)
            [28-47]  Hero hand features (pair, two-pair, flush draw, etc.)
            [48-57]  Action sequence encoding (last 5 actions × 2 features each)
            [58-79]  Padding zeros (reserved for future features)
        """
        import torch

        features = [0.0] * self._feature_dim

        # Street
        street_map = {"flop": 0, "turn": 1, "river": 2, "river_2": 3}
        street_idx = street_map.get(state.street.lower(), 0)
        features[street_idx] = 1.0

        # SPR
        spr = min(state.hero_stack_bb / max(state.pot_bb, 0.01), 10.0)
        features[4] = spr / 10.0  # normalise to [0, 1]

        # Pot
        features[5] = min(state.pot_bb, 200.0) / 200.0

        # Position
        ip_positions = {"BTN", "CO", "HJ", "UTG", "UTG+1", "MP"}
        features[6] = 1.0 if state.hero_position in ip_positions else 0.0

        # Board texture (simplified)
        board_features = _encode_board(state.board)
        features[8:28] = board_features[:20]

        # Hero hand
        hero_features = _encode_hand_on_board(state.hero_hand, state.board)
        features[28:48] = hero_features[:20]

        # Action sequence
        action_features = _encode_actions(state.action_sequence, state.pot_bb)
        features[48:58] = action_features[:10]

        return torch.tensor([features], dtype=torch.float32)


# ---------------------------------------------------------------------------
# Feature encoding helpers
# ---------------------------------------------------------------------------

RANK_ORDER = "23456789TJQKA"
SUIT_ORDER  = "hsdc"

def _encode_board(board: list[str]) -> list[float]:
    """20-dim board texture encoding."""
    features = [0.0] * 20
    if not board:
        return features

    ranks = [c[0] for c in board]
    suits = [c[1] for c in board]

    # Flush draw present (2+ suited on board)
    suit_counts = {s: suits.count(s) for s in set(suits)}
    max_suit = max(suit_counts.values()) if suit_counts else 0
    features[0] = 1.0 if max_suit >= 2 else 0.0
    features[1] = 1.0 if max_suit >= 3 else 0.0   # monotone

    # Paired board
    rank_counts = {r: ranks.count(r) for r in set(ranks)}
    features[2] = 1.0 if max(rank_counts.values()) >= 2 else 0.0
    features[3] = 1.0 if max(rank_counts.values()) >= 3 else 0.0

    # High card on board
    rank_vals = {r: i for i, r in enumerate(RANK_ORDER)}
    max_rank = max(rank_vals.get(r, 0) for r in ranks)
    features[4] = max_rank / 12.0  # normalise

    # Connected (straight draw possible)
    rank_indices = sorted(rank_vals.get(r, 0) for r in ranks)
    if len(rank_indices) >= 2:
        spread = rank_indices[-1] - rank_indices[0]
        features[5] = 1.0 if spread <= 4 else 0.0  # within 4 ranks

    return features


def _encode_hand_on_board(hero_hand: list[str], board: list[str]) -> list[float]:
    """20-dim hero hand × board interaction features."""
    features = [0.0] * 20
    if not hero_hand or not board:
        return features

    all_cards = hero_hand + board
    ranks = [c[0] for c in all_cards]
    suits = [c[1] for c in all_cards]
    hero_ranks = [c[0] for c in hero_hand]
    hero_suits = [c[1] for c in hero_hand]

    rank_counts = {r: ranks.count(r) for r in set(ranks)}

    # Pair, two-pair, set, quads
    pair_count = sum(1 for v in rank_counts.values() if v >= 2)
    features[0] = 1.0 if pair_count >= 1 else 0.0
    features[1] = 1.0 if pair_count >= 2 else 0.0
    features[2] = 1.0 if any(v >= 3 for v in rank_counts.values()) else 0.0

    # Top pair (hero pairs highest board card)
    board_ranks = [c[0] for c in board]
    rank_vals = {r: i for i, r in enumerate(RANK_ORDER)}
    if board_ranks:
        top_board_rank = max(board_ranks, key=lambda r: rank_vals.get(r, 0))
        features[3] = 1.0 if top_board_rank in hero_ranks else 0.0

    # Flush draw (hero has 2 suited + 2 on board in same suit)
    for s in SUIT_ORDER:
        hero_of_suit = hero_suits.count(s)
        board_of_suit = [c[1] for c in board].count(s)
        if hero_of_suit >= 1 and hero_of_suit + board_of_suit >= 4:
            features[4] = 1.0
            break
        if hero_of_suit >= 2 and hero_of_suit + board_of_suit >= 4:
            features[5] = 1.0  # nut flush draw
            break

    # Straight draw (simplified: check if hero contributes to 4-card straight)
    all_rank_indices = sorted(set(rank_vals.get(r, 0) for r in ranks))
    for i in range(len(all_rank_indices) - 3):
        window = all_rank_indices[i:i+4]
        if window[-1] - window[0] <= 4 and len(window) == 4:
            features[6] = 1.0
            break

    return features


def _encode_actions(
    action_sequence: list[dict],
    pot_bb: float,
) -> list[float]:
    """10-dim action sequence encoding (last 5 actions × 2 features)."""
    features = [0.0] * 10
    recent = action_sequence[-5:] if len(action_sequence) >= 5 else action_sequence
    for i, action in enumerate(recent):
        act = action.get("action", "")
        size = action.get("size_bb", 0.0)
        if pot_bb > 0:
            size_ratio = min(size / pot_bb, 3.0) / 3.0
        else:
            size_ratio = 0.0
        action_type_code = {"check": 0.0, "fold": 0.1, "call": 0.3,
                            "bet": 0.7, "raise": 0.9}.get(act, 0.5)
        features[i * 2]     = action_type_code
        features[i * 2 + 1] = size_ratio
    return features
