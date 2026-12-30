"""Estimate remaining comparisons and time without enumerating extra outfits."""
from collections import Counter
from time import perf_counter

from equipment_damage_rules import AMMO, COSTUME_HOLES, LEFT, RIGHT


def part_work(search, part, hand):
    """Approximate the shortlist expansions performed in improve_part."""
    scope = search.parts[part]
    bodies = search.bodies_by_part.get(part, ())
    width = 20 if search.strategy == "deep" else search.WIDTH
    groups = Counter()
    total = 1
    for gear in bodies:
        if part == RIGHT and hand is not None and search.rules.blocks_left(gear) != hand:
            continue
        item = search.rules.item(gear.name)
        positions = COSTUME_HOLES.get(part, range(min(4, int(item.get("slot", 0)))))
        variants = 1
        if scope.enchants and any(scope.holes) and part not in COSTUME_HOLES:
            for route in search.complete_routes(part, gear, scope):
                pool = 1
                for j, names in route:
                    if scope.holes[j]:
                        pool *= len(search.enchant_choices(names))
                        if pool > search.WIDTH:
                            total += pool
                            pool = search.WIDTH
                variants += pool
        total += variants
        for j in positions:
            if scope.holes[j]:
                cards = (search.candidates[part, j] if part in COSTUME_HOLES
                         else search.cards_for(part, gear))
                groups[j, len(cards)] += variants
    if part in COSTUME_HOLES and not bodies:
        total += sum(len(search.candidates[part, j]) for j in COSTUME_HOLES[part] if scope.holes[j])
    total += sum(min(width, size) * (cards + 1) for (_, cards), size in groups.items())
    return total + min(search.shortlist, total)


class SearchForecast:
    def __init__(self, search, routes, emit):
        self.emit = emit
        self.pending = {}
        self.screen_time = self.verify_time = 0.
        self.screened = self.verified = 0
        self.count = search.count
        self.limit = search.shortlist
        work = {}
        for hand, _ in routes:
            parts = {}
            for part in search.parts:
                if search.stop():
                    return
                if hand and part == LEFT:
                    continue
                if part == AMMO and not search.bodies_by_part.get(part):
                    continue
                key = (part, hand if part == RIGHT else None)
                if key not in work:
                    work[key] = part_work(search, part, hand)
                parts[part] = work[key]
            if search.strategy == "deep" and len(parts) > 1:
                parts["pairs"] = 25 * len(parts) * (len(parts) - 1) // 2
            for turn in range(search.rounds):
                sets = len(search.set_groups) + (len(search.joined_groups) if turn else 0)
                self.pending[hand, turn, "sets"] = (sets + 1, min(sets, max(search.FINALISTS, self.limit)))
                for part, size in parts.items():
                    self.pending[hand, turn, part] = (size, min(size, self.limit))
        self.start = perf_counter()
        self.report()

    def report(self, batch=0):
        remaining = sum(n for n, _ in self.pending.values())
        checks = batch + sum(n for _, n in self.pending.values())
        seconds = None
        if self.screened and (self.verified or not checks):
            seconds = (remaining * self.screen_time / self.screened
                       + checks * self.verify_time / max(1, self.verified))
        self.emit(self.count + remaining, seconds)

    def screening_done(self, key, count, batch):
        now = perf_counter()
        size = count - self.count
        self.screened += size
        self.screen_time += now - self.start
        self.count, self.start = count, now
        self.pending.pop(key, None)
        hand, turn, part = key
        # Actual expansions and cache misses predict subsequent passes better
        # than raw catalog sizes. Keep first-round and joined sets separate.
        for other in self.pending:
            h, t, p = other
            if p != part or (h != hand and part == RIGHT) or (part == "sets" and bool(t) != bool(turn)):
                continue
            _, expected = self.pending[other]
            self.pending[other] = (size, batch if h == hand else expected)
        self.report(batch)

    def verified_batch(self, batch):
        now = perf_counter()
        if batch:
            self.verify_time += now - self.start
            self.verified += batch
        self.start = now
        self.report()

    def skip(self, hand, turn, part=None):
        for key in list(self.pending):
            h, t, p = key
            if h == hand and (t >= turn if part is None else t == turn and p == part):
                del self.pending[key]
        self.report()
