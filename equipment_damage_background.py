"""Run CPU-heavy comparisons in a separate interpreter, away from Qt."""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from itertools import islice
from multiprocessing import get_context

from equipment_damage_score import DamageSearch


def _init_verifier(runtime, options):
    # Each spawned interpreter builds its own read-only indexes once. Never
    # pickle the coordinator, its SQLite connection or its mutable ranking.
    global _verifier
    _verifier = DamageSearch(runtime, **options)
    _verifier.prepare_context()


def _verify_outfit(outfit):
    return _verifier.evaluate_candidate(outfit)


def _verify_steady(plan):
    return _verifier.with_steady(plan)


class CorePool:
    def __init__(self, runtime, options):
        self.pool = ProcessPoolExecutor(
            max_workers=options["workers"], mp_context=get_context("spawn"),
            initializer=_init_verifier, initargs=(runtime, {k: v for k, v in options.items() if k != "cache"}))

    def submit(self, function, arg):
        target = {DamageSearch.evaluate_candidate: _verify_outfit, DamageSearch.with_steady: _verify_steady}[function.__func__]
        return self.pool.submit(target, arg)

    def shutdown(self, **kwargs):
        self.pool.shutdown(**kwargs)


def _compare(pipe, cancelled, runtime, options):
    with pipe:
        try:
            for target in (runtime.data.parsed_items, runtime.data.equipment_data):
                while batch := pipe.recv():
                    target.update(batch)
            search = DamageSearch(runtime, **options)
            search.run(cancelled.is_set,
                       lambda n, title: pipe.send(("progress", (n, title))),
                       lambda snapshot: pipe.send(("comparison", snapshot)),
                       lambda count, seconds: pipe.send(("forecast", (count, seconds))),
                       lambda width: pipe.send(("workers", (width, search.multicore))),
                       pool_factory=lambda: CorePool(runtime, dict(options, workers=search.workers)))
            if cancelled.is_set():
                return
            # Only send the state needed for ranking, browsing and rechecking a swap.
            fields = ("baseline", "best", "labels", "attack", "goals", "required", "preferred",
                      "count", "issues", "catalog_breakdown", "job_blocks", "_verified", "packages", "batch_width", "multicore")
            for offset in range(0, len(search.catalog), 1000):
                pipe.send(("catalog", search.catalog[offset:offset + 1000]))
            for key in ("enchant_tables", "enchant_targets", "enchant_ids"):
                pipe.send(("rules", (key, getattr(search.rules, key))))
            pipe.send(("done", {key: getattr(search, key) for key in fields}))
        except Exception as exc:
            if not cancelled.is_set():
                pipe.send(("error", str(exc) or type(exc).__name__))


def run_background(runtime, options, stop, progress, comparison, forecast=None, worker_update=None):
    """Called by the relay thread. Keep large pickles and process waits off the UI."""
    ctx = get_context("spawn")
    cancelled = ctx.Event()
    data = replace(runtime.data, parsed_items={}, equipment_data={}, item_name_index=None)
    pipe, child = ctx.Pipe()
    process = ctx.Process(target=_compare, args=(child, cancelled, replace(runtime, data=data), options),
                          daemon=not options.get("multicore", False))
    with pipe, child:
        try:
            process.start()
        except PermissionError as exc:
            # The caller is already a Qt worker thread. Keep the UI event loop
            # free even on desktops that prohibit spawning child processes.
            message = f"系統拒絕啟動獨立程序，已改用背景執行緒比對。{exc}"
            progress(0, message)
            search = DamageSearch(runtime, **options)
            search.multicore = False
            search.issue(message)
            search.run(stop, progress, comparison, forecast,
                       (lambda width: worker_update(width, False)) if worker_update else None)
            return search
        child.close()
        try:
            # Limit how long any one serialization can hold the desktop's GIL.
            for mapping in (runtime.data.parsed_items, runtime.data.equipment_data):
                entries = iter(mapping.items())
                while batch := dict(islice(entries, 500)):
                    if stop():
                        return
                    pipe.send(batch)
                pipe.send(None)
            search = DamageSearch(runtime, **options)
            while not stop():
                if not pipe.poll(.05):
                    continue
                kind, value = pipe.recv()
                if kind == "progress":
                    progress(*value)
                elif kind == "comparison":
                    comparison(value)
                elif kind == "forecast" and forecast:
                    forecast(*value)
                elif kind == "workers" and worker_update:
                    worker_update(*value)
                elif kind == "catalog":
                    search.catalog.extend(value)
                elif kind == "rules":
                    setattr(search.rules, *value)
                elif kind == "error":
                    raise RuntimeError(value)
                elif kind == "done":
                    vars(search).update(value)
                    return search
        except (EOFError, BrokenPipeError) as exc:
            raise RuntimeError("背景比對程序意外結束，請重新搜尋。") from exc
        finally:
            cancelled.set()
            pipe.close()
            process.join(5 if options.get("multicore") else 1)
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()
