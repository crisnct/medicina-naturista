"""The KGE trainer of level 4 (plan 2026-11-27 6.6, E15); run it with the `.venv-kge` interpreter.

    .venv-kge/Scripts/python.exe src/scripts/kge_worker.py <folder>

<folder> holds triples.tsv (head, relation, tail per line; the positive relations already merged
into `helps`, the level-0 co-mentions as `co_mentioned`), products.txt and conditions.txt. The
worker trains ComplEx with N3 regularization (Lacroix et al. 2018): 1-vs-all cross-entropy over
every node (the scores in bfloat16), a reciprocal relation for each relation, Adagrad, the `helps` triples repeated
HELPS_REPEAT times; once per seed, one after the other (several trainings on one GPU are much
slower on Windows). A pair (p, c) scores ComplEx(p, helps, c) + ComplEx(c, helps^-1, p), averaged
over the seeds. It writes scores.npy (products x conditions, float32; -inf for a node the triples
lack) and products.npy (seeds x products x width: each seed's product vectors, unit length, for
the cosine of the explanations), then prints one JSON line {"done": ...}. Progress is one JSON line
per epoch on stdout; an error is one line "KGE_<CODE>: ..." on stderr and exit code 2.

Only torch and numpy: the project's packages are not installed in this environment. CUDA only:
on the CPU a training would take a large share of an hour, so the worker refuses to run there.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import torch

# The method measured in aiWork/e15-kge (plan 6.6.1). A change that alters the scores bumps
# KGE_VERSION in backend/ai/knowledge_kge.py, which makes the published level 6 outdated.
DIM = 200
EPOCHS = 60
# 16384 rows per step, the 1-vs-all scores in bfloat16: about 2.2 times faster than 1000 rows in
# float32 (synthetic timing, 2026-12-20), ~5.3 GB of VRAM at its peak (see VRAM_NEEDED_GB).
BATCH = 16384
LEARNING_RATE = 0.1
N3_WEIGHT = 0.01
INIT_STD = 1e-3
HELPS_REPEAT = 3
SEEDS = (42, 2, 3)
HELPS = "helps"


def fail(code: str, message: str) -> int:
    print(f"KGE_{code}: {message}", file=sys.stderr, flush=True)
    return 2


def emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload), flush=True)


def read_triples(path: Path) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            rows.append((parts[0], parts[1], parts[2]))
    return rows


class ComplEx(torch.nn.Module):
    def __init__(self, entities: int, relations: int) -> None:
        super().__init__()
        self.entity = torch.nn.Embedding(entities, 2 * DIM)
        self.relation = torch.nn.Embedding(relations, 2 * DIM)
        torch.nn.init.normal_(self.entity.weight, std=INIT_STD)
        torch.nn.init.normal_(self.relation.weight, std=INIT_STD)

    def query(
        self, heads: torch.Tensor, relations: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        h, r = self.entity(heads), self.relation(relations)
        hr, hi = h[:, :DIM], h[:, DIM:]
        rr, ri = r[:, :DIM], r[:, DIM:]
        return torch.cat([hr * rr - hi * ri, hr * ri + hi * rr], dim=1), h, r

    # N3 acts on the modulus of each complex coordinate.
    @staticmethod
    def modulus(x: torch.Tensor) -> torch.Tensor:
        return torch.sqrt(x[:, :DIM] ** 2 + x[:, DIM:] ** 2 + 1e-12)


def train(
    train_rows: torch.Tensor,
    entities: int,
    relations: int,
    seed: int,
    on_epoch: Callable[[int, float], None],
) -> ComplEx:
    torch.manual_seed(seed)
    order_rng = np.random.default_rng(seed)
    model = ComplEx(entities, relations).cuda()
    optimizer = torch.optim.Adagrad(model.parameters(), lr=LEARNING_RATE)
    loss_fn = torch.nn.CrossEntropyLoss()
    size = int(train_rows.shape[0])
    for epoch in range(1, EPOCHS + 1):
        order = torch.from_numpy(order_rng.permutation(size)).cuda()
        total = torch.zeros((), device="cuda")
        batches = 0
        for start in range(0, size, BATCH):
            batch = train_rows[order[start : start + BATCH]]
            q, h, r = model.query(batch[:, 0], batch[:, 1])
            with torch.autocast("cuda", dtype=torch.bfloat16):
                scores = q @ model.entity.weight.t()
            t = model.entity(batch[:, 2])
            n3 = (model.modulus(h) ** 3 + model.modulus(r) ** 3 + model.modulus(t) ** 3).sum()
            loss = loss_fn(scores.float(), batch[:, 2]) + N3_WEIGHT * n3 / len(batch)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            total += loss.detach()
            batches += 1
        on_epoch(epoch, float(total) / max(1, batches))
    return model


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return fail("USAGE", "kge_worker.py <folder>")
    folder = Path(argv[1])
    if not torch.cuda.is_available():
        return fail("CUDA_UNAVAILABLE", "no CUDA GPU is visible to torch")
    torch.backends.cuda.matmul.allow_tf32 = True
    started = time.monotonic()
    rows = read_triples(folder / "triples.tsv")
    products = (folder / "products.txt").read_text(encoding="utf-8").splitlines()
    conditions = (folder / "conditions.txt").read_text(encoding="utf-8").splitlines()
    if not rows or not products or not conditions:
        return fail("EMPTY_INPUT", "no triples, products or conditions")
    entities = sorted({row[0] for row in rows} | {row[2] for row in rows})
    relations = sorted({row[1] for row in rows})
    if HELPS not in relations:
        return fail("EMPTY_INPUT", "no helps triple")
    entity_id = {name: index for index, name in enumerate(entities)}
    relation_id = {name: index for index, name in enumerate(relations)}
    count = len(relations)
    triples = np.array(
        [(entity_id[h], relation_id[r], entity_id[t]) for h, r, t in rows], dtype=np.int64
    )
    helps = triples[triples[:, 1] == relation_id[HELPS]]
    triples = np.concatenate([triples] + [helps] * (HELPS_REPEAT - 1))
    # Reciprocal relations: (t, r + count, h) for every (h, r, t).
    reciprocal = triples[:, [2, 1, 0]] + np.array([0, count, 0])
    free_bytes, total_bytes = torch.cuda.mem_get_info()
    emit(
        {
            "start": True,
            "triples": len(rows),
            "entities": len(entities),
            "seeds": len(SEEDS),
            "epochs": EPOCHS,
            "device": torch.cuda.get_device_name(0),
            "vram_free_gb": round(free_bytes / 1024**3, 2),
            "vram_total_gb": round(total_bytes / 1024**3, 2),
        }
    )
    train_rows = torch.from_numpy(np.concatenate([triples, reciprocal])).cuda()
    product_rows = np.array([i for i, key in enumerate(products) if key in entity_id], dtype=int)
    condition_rows = np.array(
        [i for i, key in enumerate(conditions) if key in entity_id], dtype=int
    )
    product_ids = torch.tensor([entity_id[products[i]] for i in product_rows], device="cuda")
    condition_ids = torch.tensor([entity_id[conditions[i]] for i in condition_rows], device="cuda")
    total = np.zeros((len(products), len(conditions)), dtype=np.float64)
    vectors = np.zeros((len(SEEDS), len(products), 2 * DIM), dtype=np.float32)
    losses: list[list[float]] = []
    for number, seed in enumerate(SEEDS, start=1):
        seed_losses: list[float] = []

        def on_epoch(epoch: int, loss: float, number: int = number) -> None:
            seed_losses.append(loss)
            emit({"seed": number, "epoch": epoch, "loss": round(loss, 4)})

        model = train(train_rows, len(entities), 2 * count, seed, on_epoch)
        model.eval()
        with torch.no_grad():
            relation = relation_id[HELPS]
            q, _, _ = model.query(product_ids, torch.full_like(product_ids, relation))
            forward = q @ model.entity(condition_ids).t()
            q, _, _ = model.query(condition_ids, torch.full_like(condition_ids, relation + count))
            backward = (q @ model.entity(product_ids).t()).t()
            both = (forward + backward).double().cpu().numpy()
            total[np.ix_(product_rows, condition_rows)] += both
            found = model.entity(product_ids)
            found = found / found.norm(dim=1, keepdim=True).clamp_min(1e-12)
            vectors[number - 1, product_rows] = found.float().cpu().numpy()
        losses.append(seed_losses)
        del model
        torch.cuda.empty_cache()
    scores = np.full((len(products), len(conditions)), -np.inf, dtype=np.float32)
    scores[np.ix_(product_rows, condition_rows)] = (
        total[np.ix_(product_rows, condition_rows)] / len(SEEDS)
    ).astype(np.float32)
    np.save(folder / "scores.npy", scores)
    np.save(folder / "products.npy", vectors)
    emit(
        {
            "done": True,
            "seconds": round(time.monotonic() - started, 1),
            "vram_peak_gb": round(torch.cuda.max_memory_reserved() / 1024**3, 2),
            "loss_first": [round(found[0], 4) for found in losses],
            "loss_last": [round(found[-1], 4) for found in losses],
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
