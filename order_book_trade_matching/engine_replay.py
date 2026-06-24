"""
Event-sourced wrapper: journal every input command BEFORE applying it.
Recovery = load latest snapshot + replay journal tail. Deterministic engine
=> identical trades on replay => idempotent downstream via trade.seq.
"""
import json
from order_book import OrderBook, Side, OrderType


class Engine:
    def __init__(self, symbol, journal_path):
        self.symbol = symbol
        self.journal_path = journal_path
        self.book = OrderBook(symbol)
        self.applied_seq = 0  # last command seq applied

    def _journal(self, cmd: dict):
        # append-only; in production: fsync / group-commit / replicate before ack
        with open(self.journal_path, "a") as f:
            f.write(json.dumps(cmd) + "\n")

    def handle(self, cmd: dict):
        """cmd already carries a global 'seq' assigned by the sequencer."""
        self._journal(cmd)              # durability BEFORE processing
        return self._apply(cmd)

    def _apply(self, cmd: dict):
        self.applied_seq = cmd["seq"]
        if cmd["op"] == "submit":
            return self.book.submit(cmd["order_id"], Side[cmd["side"]],
                                    cmd["price"], cmd["qty"],
                                    OrderType[cmd["type"]])
        if cmd["op"] == "cancel":
            self.book.cancel(cmd["order_id"])
            return []
        if cmd["op"] == "modify":
            return self.book.modify(cmd["order_id"], cmd["price"], cmd["qty"])
        return []

    def replay(self):
        """Rebuild state from the journal (skip already-snapshotted seqs)."""
        try:
            with open(self.journal_path) as f:
                for line in f:
                    cmd = json.loads(line)
                    if cmd["seq"] > self.applied_seq:
                        self._apply(cmd)
        except FileNotFoundError:
            pass


def make_cmds():
    return [
        {"seq": 1, "op": "submit", "order_id": 1, "side": "SELL",
            "price": 101, "qty": 10, "type": "LIMIT"},
        {"seq": 2, "op": "submit", "order_id": 2, "side": "BUY",
            "price": 100, "qty": 5,  "type": "LIMIT"},
        {"seq": 3, "op": "submit", "order_id": 3, "side": "BUY",
            "price": 101, "qty": 4,  "type": "LIMIT"},
        {"seq": 4, "op": "cancel", "order_id": 2},
        {"seq": 5, "op": "submit", "order_id": 4, "side": "BUY",
            "price": 101, "qty": 8,  "type": "LIMIT"},
    ]


if __name__ == "__main__":
    import os
    path = "/tmp/journal.log"
    if os.path.exists(path):
        os.remove(path)

    # --- live run ---
    e1 = Engine("TEST", path)
    live_trades = []
    for c in make_cmds():
        live_trades.extend(e1.handle(c))
    live = [(t.seq, t.price, t.quantity, t.taker_id, t.maker_id)
            for t in live_trades]
    live_state = e1.book.depth()

    # --- simulate crash + recovery: brand new engine, replay journal ---
    e2 = Engine("TEST", path)
    e2.replay()
    recovered_state = e2.book.depth()

    print("live trades   :", live)
    print("live state    :", live_state)
    print("recovered     :", recovered_state)
    assert live_state == recovered_state, "recovery diverged!"
    print("\nRECOVERY MATCHES LIVE STATE — deterministic replay verified")
