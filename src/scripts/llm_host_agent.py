"""Windows host agent for the local LLMs: Colibri, llama.cpp, the host Ollama and the knowledge build.

For Colibri: memory status, `coli plan` checks, start and stop of the server. For llama.cpp: start
and stop of llama-server (/llamacpp/...). Only one of the two runs: each start stops the other.
For Ollama: stop and start of its process tree, the load of a model (Colibri's model leaves first,
and llama.cpp's before a load on the GPU; the agent itself always stays), and the unload of the
models that hold GPU memory, which the llm-orchestrator asks for before every vLLM start, and the
release of one model (the app's classifier). For all of them: the loaded models and their RAM/VRAM
split (GET /models). For the multilevel knowledge: the
levels' build (scripts/build_knowledge.py in the repository's virtual environment), one level at a
time with the others queued, its graceful stop, and its pause during a local report (/knowledge).
For the app's sources: the ingestion of one uploaded batch (scripts/ingest_sources.py, /ingest),
never beside a knowledge build, and the corpus files with their hashes (/corpus).

Standard library only, run by the system Python at logon (llm_host_agent_startup.ps1), because
the app runs in Docker and can neither read the host's memory nor start a Windows process. It
loads no model itself. It listens on loopback only and accepts no Host header but its own names,
so a web page cannot reach it through DNS rebinding, and it refuses any change a browser asks
for (a cross-site form or fetch from a page, even one on localhost); Docker Desktop forwards
host.docker.internal to the host's loopback, which is how the app and the orchestrator call it.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

logger = logging.getLogger("naturist.llm_host_agent")

LISTEN_HOST = "127.0.0.1"
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "host.docker.internal"})
# Only a browser sends these, and no browser page is a client: a change it asks for is refused.
BROWSER_HEADERS = ("Origin", "Referer", "Sec-Fetch-Site")
PLAN_TIMEOUT_SECONDS = 180
COMMAND_TIMEOUT_SECONDS = 20
HEALTH_TIMEOUT_SECONDS = 2.0
PORT_PROBE_SECONDS = 0.3
STOP_WAIT_SECONDS = 15.0
# The engine writes its expert history (.coli_usage), from which the next start puts the most used
# experts on the GPU, only when the server ends on its own; Windows has no SIGTERM, so a forced
# kill lost it and the GPU took its experts in file order. With the history of one report a decode
# step took 517 ms instead of 616 (2026-11-25). `coli stop` asks the server through a file in the
# temp folder (it inherits the agent's), and the server lets the engine drain for up to 30 s.
GRACEFUL_STOP_SECONDS = 60.0
# Docker Desktop's VM and what frees its page cache (run as root inside it, see release_wsl_cache).
WSL_DISTRO = "docker-desktop"
WSL_RELEASE_SCRIPT = (
    "sync; echo 3 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory; free -m"
)
# Every child gets stdin=DEVNULL: under the logon task's pythonw the agent has no console, and
# `wsl` and `coli plan` then hung until their timeouts (2026-11-26).
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_START_SECONDS = 60.0
# A model left on the GPU makes a vLLM server exit on startup; the orchestrator refuses the start
# when the models are still loaded after this long.
OLLAMA_UNLOAD_SECONDS = 30.0
OLLAMA_POLL_SECONDS = 2.0
OLLAMA_REQUEST_TIMEOUT_SECONDS = 10.0
# A model read from a cold disk; the question embedder takes ~3.5 s from the page cache.
OLLAMA_LOAD_TIMEOUT_SECONDS = 180.0
# The largest request body the agent reads (a load request is a few hundred bytes).
MAX_BODY_BYTES = 16384
# One expert slot per layer is tiny next to the dense part and the runtime; the server also keeps
# a margin outside its budget. Together they are about this much on top of dense + runtime.
RAM_MINIMUM_MARGIN_GB = 1.0
DEFAULT_THREADS = 23
# Expert slots per layer (~0.8 GB per 10). The planner picked 42 with ~14 GB available, and a
# 1k-token prompt then gave no token in 12 minutes; 100 read it in 105 s (2026-11-25). One prompt
# chunk needs more experts per layer than a small cache holds, so the reads go one by one.
DEFAULT_CAP = 110
# With less RAM the cap shrinks to what is left after the server's fixed part (resident weights,
# KV and state, prefill workspace, prefix store: ~8 GiB) and a 1 GiB margin, at ~0.068 GiB a slot
# per layer: at ~15 GB available cap 110 made Windows page and read a prompt at 19 tok/s, cap 88
# at 28 tok/s, with the same decode (2026-11-26).
CAP_FIXED_GB = 9.0
CAP_SLOT_GB = 0.068
MIN_ADAPTIVE_CAP = 40
# Prompt rows whose routed experts the CPU computes in one pass (Q38_PREFILL_BATCH_ROWS). With
# Colibri's 32 the CPU expanded every expert's 2-bit weights again for each 32 rows: a
# 3,100-token prompt read at 10.8 tok/s, at 2048 rows (one CUDA chain chunk) at 25.2 tok/s
# (2026-11-25). Bounded by the engine's 8192.
DEFAULT_PREFILL_ROWS = 2048
MAX_PREFILL_ROWS = 8192
# One row of Qwen3.8-Flash-Next's MoE prefill scratch (family_registry.py, moe_row_bytes: 512
# experts, top-10, hidden 2560, expert width 640). Colibri's workspace cap (64 MiB) holds ~240 of
# them, so the agent raises it to half a MiB a row; `coli plan` prices only the 64 MiB, so the
# rest is added to the RAM minimum.
# COLI_PREFIX_STORE_MB: the prompts Colibri keeps in RAM to reuse their beginning.
PREFIX_STORE_MIB = 512
# CUDA_EXPERT_GB, the VRAM Colibri may fill with its trunk and experts, is the free VRAM nvidia-smi
# reports less this much. With 10.5 of 11.0 GiB the GPU held 1,724 experts instead of 783, nothing
# spilled into shared memory, and a decode step took 360 ms instead of 501 (5.3 tok/s instead of
# 4.0; aiplans/2026-11-25-performanta-colibri.md).
VRAM_HEADROOM_GB = 0.5
# The Colibri engine process (coli.cmd starts Python, which starts it); it holds the model's RAM.
COLIBRI_ENGINE_IMAGE = "qwen38.exe"
# llama-server with Qwen 3.6 35B-A3B (plan 2026-12-22), as measured in its F0 on the 12 GB GPU: two
# slots of 32,768 tokens, every layer on the GPU with the experts in RAM (--fit, on by default) and
# the MTP head of the model file drafting tokens. The app's catalog holds the same numbers: change
# both together. The thinking limit here is the server's default; each request sends its own.
LLAMACPP_ENGINE_IMAGE = "llama-server.exe"
LLAMACPP_ALIAS = "qwen3.6-35b-a3b"
LLAMACPP_SLOTS = 2
LLAMACPP_SLOT_TOKENS = 32768
LLAMACPP_THINKING_TOKENS = 3000
# More threads changed the speed within its noise, so the other cores stay free.
LLAMACPP_THREADS = 8
PREFILL_ROW_KIB = 270
PREFILL_WORKSPACE_MIB_PER_ROW = 0.5
COLIBRI_PREFILL_WORKSPACE_MIB = 64
# The knowledge build. It watches the stop file (knowledge_stop_file) and, once it appears,
# finishes its requests in flight, stops the model servers it started, pauses its run and exits
# with 130.
# Every level is built by the knowledge build, and so is the search formula's evaluation (same
# script, same queue). The levels' names are core.learning's, repeated here because the agent
# imports nothing of the application: change both together. The dreams are a loop that runs until
# stopped (plan 2026-12-08): they always wait last in the queue and give their place to any other
# level started while they run (D5): the agent stops them between two iterations, runs the others,
# then queues them again.
INDEX_LEVEL = "index"
POSITIVE_LEVEL = "rankings"
SAFETY_LEVEL = "safety"
SUBSTANCES_LEVEL = "substances"
MICROBES_LEVEL = "microbes"
FACTS_LEVEL = "facts"
DOSSIERS_LEVEL = "dossiers"
THEMES_LEVEL = "themes"
LINKS_LEVEL = "links"
DREAMS_LEVEL = "dreams"
FORMULA_LEVEL = "formula"
# The safety lists' product warnings (core.learning.WARNINGS_JOB): a job of the pool, not a level;
# `build_knowledge --level safety --caution`, no model, a few seconds.
WARNINGS_JOB = "warnings"
LOOP_LEVEL = DREAMS_LEVEL
# The links: the admin chooses what ranks their hypotheses, the KGE or Adamic-Adar.
RANKING_LEVEL = LINKS_LEVEL
RANKINGS = ("kge", "adamic_adar")
# The levels that write hypotheses: the admin may ask them to check the scientific studies
# (`--studies`), each on its own.
STUDY_LEVELS = (LINKS_LEVEL, DREAMS_LEVEL)
# The order the levels run in (core.learning.LEVEL_ORDER): the substances read only the catalog and
# come after the safety lists (plan 2026-12-15); their microbes read them and follow (plan
# 2026-12-18).
LEVEL_ORDER = (
    INDEX_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    SUBSTANCES_LEVEL,
    MICROBES_LEVEL,
    FACTS_LEVEL,
    DOSSIERS_LEVEL,
    THEMES_LEVEL,
    LINKS_LEVEL,
    DREAMS_LEVEL,
)
KNOWLEDGE_LEVELS = frozenset({*LEVEL_ORDER, FORMULA_LEVEL, WARNINGS_JOB})


# The pool's default order: the levels in LEVEL_ORDER (each after those it reads), the warnings right
# after the rankings (they read them), the formula after the levels, the dreams' loop last (it never
# ends on its own). The admin may arrange the waiting levels otherwise (KnowledgeJobs.reorder).
def _ordered(levels: Iterable[str]) -> list[str]:
    def place(level: str) -> float:
        if level == WARNINGS_JOB:
            return LEVEL_ORDER.index(POSITIVE_LEVEL) + 0.5
        return LEVEL_ORDER.index(level) if level in LEVEL_ORDER else len(LEVEL_ORDER)

    return sorted(levels, key=lambda level: (level == LOOP_LEVEL, place(level)))


# The admin's "shut down when the pool ends": after the pool's last level exited, the page shows
# this countdown (unticking the box cancels it), then Windows gets SHUTDOWN_GRACE_SECONDS more.
LEARNING_SHUTDOWN_COUNTDOWN_SECONDS = 120
KNOWLEDGE_STOP_NAME = "medicina-knowledge-build.stop"
# The admin's "retry" for a links build waiting for GPU memory before its KGE training; the build
# watches it like the stop file (scripts.knowledge_signals.RETRY_FILE_NAME).
KNOWLEDGE_RETRY_NAME = "medicina-knowledge-build.retry"
KNOWLEDGE_STOPPED_EXIT = 130
# The running build's process id and level, written at its start and removed at its exit, so an agent
# restarted meanwhile takes the build over instead of losing it (KnowledgeJobs.adopt).
KNOWLEDGE_JOB_NAME = "medicina-knowledge-build.job"
# The source ingestion (plan 2026-12-14): the batches' folder and the corpus, relative to the
# repository, as the app's docker-compose.yaml mounts them; the batch's own log; and the job file of
# the running process, which a restarted agent takes over.
INGEST_DIR = Path("var") / "ingest"
DOCUMENTS_DIR = Path("medicina-naturista-documente") / "data" / "documents"
INGEST_LOG_NAME = "process.log"
INGEST_JOB_NAME = "medicina-ingest.job"
INGEST_STOPPED_EXIT = 130
_BATCH_ID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
# Where a failed build's error code is looked for (its last lines), e.g. KNOWLEDGE_BUILD_RUNNING.
KNOWLEDGE_LOG_TAIL_BYTES = 8192
# What a failed process's log section keeps for the admin's error window (plan 2026-11-30, 5.2):
# the last bytes read, the last lines of the section, and the words that make an environment
# variable a secret (backend.core.error_report has the same rules; this script is stdlib only).
KNOWLEDGE_LOG_SECTION_BYTES = 1_000_000
KNOWLEDGE_LOG_SECTION_LINES = 500
_SECRET_NAME_RE = re.compile(r"PASSWORD|SECRET|TOKEN|KEY", re.IGNORECASE)
_URL_PASSWORD_RE = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^:/\s@]+:)[^@/\s]+@", re.IGNORECASE)
_KNOWLEDGE_ERROR_RE = re.compile(r"\b((?:KNOWLEDGE|INDEX|VLLM)_[A-Z_]{3,})\b")

_GB_RE = r"([0-9]+(?:\.[0-9]+)?)\s*GB"
_RAM_RE = re.compile(
    rf"^\s*RAM\s+{_GB_RE} budget\s*·\s*{_GB_RE} dense\s*·\s*{_GB_RE} runtime"
    rf"(?:\s*·\s*{_GB_RE} warm experts)?(?:\s*·\s*cap\s+(\d+)/layer)?",
    re.MULTILINE,
)
_VRAM_RE = re.compile(rf"^\s*VRAM\s+{_GB_RE} hot tier", re.MULTILINE)
_HIT_RE = re.compile(r"^\s*hit\s+(\d+)%", re.MULTILINE)
_WARN_RE = re.compile(r"^\s*warn\s+(.+?)\s*$", re.MULTILINE)
_INVALID_RE = re.compile(r"invalid resource plan:\s*(.+)")
# The planner's own words when the RAM cannot hold even one expert slot per layer; the server then
# refuses to start ("invalid resource plan").
_NO_SLOT = "cannot hold one expert slot"


@dataclass(frozen=True)
class AgentConfig:
    colibri_dir: Path
    model: Path
    port: int
    serve_port: int
    ctx: int
    model_id: str
    log_file: Path
    # OMP_NUM_THREADS of the engine; 0 leaves Colibri's own default.
    threads: int = 0
    # Expert slots per layer of `coli serve --cap`; 0 lets Colibri's planner choose.
    cap: int = 0
    # Where Colibri keeps the prompts it read between runs (Q38_PREFIX_DISK).
    prefix_dir: Path = Path(r"C:\Colibri\prefix-cache")
    # The Ollama install whose processes a Colibri report stops (its tray app restarts it).
    ollama_dir: Path = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
    # Q38_PREFILL_BATCH_ROWS of the engine; 0 leaves Colibri's own 32.
    prefill_rows: int = 0
    # The llama.cpp build's folder, its model, port and log (plan 2026-12-22).
    llamacpp_dir: Path = Path(r"D:\llama.cpp\b13599")
    llamacpp_model: Path = Path(r"D:\llama.cpp\models\Qwen3.6-35B-A3B-UD-Q4_K_M.gguf")
    llamacpp_port: int = 8012
    llamacpp_log_file: Path = Path(r"D:\llama.cpp\serve.log")

    @property
    def coli(self) -> Path:
        return self.colibri_dir / "coli.cmd"

    @property
    def llama_server(self) -> Path:
        return self.llamacpp_dir / LLAMACPP_ENGINE_IMAGE


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


# Available physical memory, standby cache included: what Windows can hand to a new process.
def ram_available_gb() -> float:
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    return round(status.ullAvailPhys / 1024**3, 1)


# Free and total memory of the first NVIDIA GPU; None when nvidia-smi is missing or fails.
def vram_gb() -> tuple[float | None, float | None]:
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.free,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            check=True,
        ).stdout
        free, total = (float(value) for value in output.splitlines()[0].split(","))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None, None
    return round(free / 1024, 1), round(total / 1024, 1)


# Physical memory in use and in total, in GB, as the app's window shows them: in use is what is not
# available (the standby cache counts as available, as in Task Manager); None when Windows fails.
def ram_usage_gb() -> tuple[float | None, float | None]:
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None, None
    used = status.ullTotalPhys - status.ullAvailPhys
    return round(used / 1024**3, 1), round(status.ullTotalPhys / 1024**3, 1)


# The first NVIDIA GPU for the app's window: its core temperature in degrees Celsius and its memory
# in use and in total in GB, read in one nvidia-smi call; None each when nvidia-smi is missing,
# fails or reports none.
def gpu_usage() -> dict[str, float | None]:
    unknown: dict[str, float | None] = {
        "gpuTemperatureC": None,
        "vramUsedGb": None,
        "vramTotalGb": None,
    }
    try:
        output = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            check=True,
        ).stdout
        temperature, used, total = (float(value) for value in output.splitlines()[0].split(","))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return unknown
    return {
        "gpuTemperatureC": temperature,
        "vramUsedGb": round(used / 1024, 1),
        "vramTotalGb": round(total / 1024, 1),
    }


# The working set of every process with this image name, in GB; None when none runs or tasklist
# fails. Its memory column is "12,345 K" or "12.345 K" depending on the locale.
def process_memory_gb(image: str) -> float | None:
    try:
        output = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    kib = 0
    for line in output.splitlines():
        fields = [field.strip('"') for field in line.split('","')]
        if len(fields) >= 5 and fields[0].lower() == image.lower():
            digits = re.sub(r"\D", "", fields[4])
            kib += int(digits) if digits else 0
    return round(kib / 1024**2, 1) if kib else None


# Docker Desktop's WSL VM keeps the files it read as cache, and Windows gets that RAM back only
# once Linux frees it. Dropping the cache and compacting the free pages (WSL returns them in whole
# blocks) before the memory is measured leaves it to Colibri. A failure only logs: the report goes
# on with the RAM there is.
def release_wsl_cache() -> None:
    before = ram_available_gb()
    try:
        completed = subprocess.run(
            ["wsl", "-d", WSL_DISTRO, "-u", "root", "-e", "sh", "-c", WSL_RELEASE_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("wsl_cache_release_failed type=%s", type(exc).__name__)
        return
    memory = next(
        (line.split() for line in completed.stdout.splitlines() if line.startswith("Mem:")), []
    )
    logger.info(
        "wsl_cache_released code=%s ram_available_gb_before=%s linux_free_mb=%s",
        completed.returncode,
        before,
        memory[3] if len(memory) > 3 else None,
    )


# The cache the available RAM leaves room for, never above the configured one; 0 keeps 0
# (Colibri's planner chooses).
def adaptive_cap(cap: int, available_gb: float) -> int:
    if cap <= 0:
        return cap
    room = int((available_gb - CAP_FIXED_GB) / CAP_SLOT_GB)
    return max(MIN_ADAPTIVE_CAP, min(cap, room))


# The scratch of a prefill pass beyond the 64 MiB `coli plan` counts, in GB.
def prefill_extra_gb(rows: int) -> float:
    return max(0.0, rows * PREFILL_ROW_KIB / 1024 - COLIBRI_PREFILL_WORKSPACE_MIB) / 1024


# The plan's figures, from the text `coli plan` prints; unknown lines are ignored. `extra_gb` is
# memory the server needs beyond what the planner prices.
def parse_plan(output: str, extra_gb: float = 0.0) -> dict[str, Any]:
    ram = _RAM_RE.search(output)
    vram = _VRAM_RE.search(output)
    hit = _HIT_RE.search(output)
    invalid = _INVALID_RE.search(output)
    warnings = list(_WARN_RE.findall(output))
    if invalid:
        warnings.append(invalid.group(1).strip())
    dense = float(ram.group(2)) if ram else None
    runtime = float(ram.group(3)) if ram else None
    cap = int(ram.group(5)) if ram and ram.group(5) else None
    valid = (
        ram is not None
        and invalid is None
        and (cap is None or cap > 0)
        and not any(_NO_SLOT in line for line in warnings)
    )
    return {
        "planValid": valid,
        "ramBudgetGb": float(ram.group(1)) if ram else None,
        "ramMinimumGb": round(dense + runtime + RAM_MINIMUM_MARGIN_GB + extra_gb, 1)
        if dense is not None and runtime is not None
        else None,
        "expertsPerLayer": cap,
        "vramHotTierGb": float(vram.group(1)) if vram else None,
        "expertResidencyPct": int(hit.group(1)) if hit else None,
        "planWarnings": warnings[:8],
    }


# Windows answers a connection to a closed loopback port only after retrying it, so the HTTP
# probe alone waited its whole 2 s timeout whenever a server was stopped, and /status took
# 4-6 s. A listening port accepts in milliseconds.
def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=PORT_PROBE_SECONDS):
            return True
    except OSError:
        return False


# llama-server listens while it loads its model and answers /health with 503 until then.
def _healthy(port: int) -> bool:
    if not _listening(port):
        return False
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/health", timeout=HEALTH_TIMEOUT_SECONDS
        ) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


# Windows 11 slows down a process without a window (pdf_paddle_worker.run_at_full_speed), and
# llama-server computes the model's experts on the CPU. The choice is per process, so the agent
# makes it for the server it starts.
def _run_at_full_speed(pid: int) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    # PROCESS_SET_INFORMATION
    handle = kernel.OpenProcess(0x0200, False, pid)
    if not handle:
        logger.warning("full_speed_refused error=%s", ctypes.get_last_error())
        return
    # ProcessPowerThrottling: version 1, the execution speed is ours to decide, and is not throttled.
    state = (ctypes.c_ulong * 3)(1, 1, 0)
    if not kernel.SetProcessInformation(
        ctypes.c_void_p(handle), 4, ctypes.byref(state), ctypes.sizeof(state)
    ):
        logger.warning("full_speed_refused error=%s", ctypes.get_last_error())
    kernel.CloseHandle(ctypes.c_void_p(handle))


# No monitoring of the slots, which shows other requests' prompts. No --cors-origins: any value
# also refuses the app, which reaches the server as host.docker.internal (403, 2026-12-22). No
# mmap: the experts read once into RAM left 7 GB free instead of 1.6, with the same speed
# (2026-12-22).
def llamacpp_command(config: AgentConfig) -> list[str]:
    return [
        str(config.llama_server),
        "--model",
        str(config.llamacpp_model),
        "--alias",
        LLAMACPP_ALIAS,
        "--host",
        "127.0.0.1",
        "--port",
        str(config.llamacpp_port),
        "--ctx-size",
        str(LLAMACPP_SLOTS * LLAMACPP_SLOT_TOKENS),
        "--parallel",
        str(LLAMACPP_SLOTS),
        "--cache-type-k",
        "q8_0",
        "--cache-type-v",
        "q8_0",
        "--load-mode",
        "none",
        "--threads",
        str(LLAMACPP_THREADS),
        "--spec-type",
        "draft-mtp",
        "--reasoning-budget",
        str(LLAMACPP_THINKING_TOKENS),
        "--no-mmproj",
        "--no-ui",
        "--no-slots",
    ]


class Agent:
    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self._process: subprocess.Popen[bytes] | None = None
        # The VRAM this agent gave the running Colibri (CUDA_EXPERT_GB); None when it started none.
        self._colibri_vram_gb: float | None = None
        self._llamacpp: subprocess.Popen[bytes] | None = None
        # The VRAM in use before this agent started llama.cpp; None when it started none.
        self._vram_before_llamacpp: float | None = None
        # One change at a time: a start must not race the stop of the same server. Reentrant,
        # because a start stops the other server under it.
        self.change_lock = threading.RLock()

    def healthy(self) -> bool:
        return _healthy(self.config.serve_port)

    def running(self) -> bool:
        return (self._process is not None and self._process.poll() is None) or self.healthy()

    def status(self) -> dict[str, Any]:
        vram_free, vram_total = vram_gb()
        healthy = self.healthy()
        return {
            "ramAvailableGb": ram_available_gb(),
            "vramFreeGb": vram_free,
            "vramTotalGb": vram_total,
            "running": healthy or (self._process is not None and self._process.poll() is None),
            "healthy": healthy,
        }

    # The memory must be measured with the server stopped: a running one already holds its share.
    def check(self) -> dict[str, Any]:
        release_wsl_cache()
        status = self.status()
        if status["healthy"]:
            return {**status, "planValid": True, "planWarnings": []}
        try:
            completed = subprocess.run(
                [
                    str(self.config.coli),
                    "plan",
                    "--model",
                    str(self.config.model),
                    "--ctx",
                    str(self.config.ctx),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=PLAN_TIMEOUT_SECONDS,
                cwd=self.config.colibri_dir,
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error("plan_failed type=%s", type(exc).__name__)
            raise AgentError(502, "PLAN_FAILED") from None
        plan = parse_plan(
            f"{completed.stdout}\n{completed.stderr}", prefill_extra_gb(self.config.prefill_rows)
        )
        # `coli plan` sizes its own cache; the server runs with the configured one, made smaller
        # when the RAM is short.
        if self.config.cap > 0 and plan["planValid"]:
            plan["expertsPerLayer"] = adaptive_cap(self.config.cap, status["ramAvailableGb"])
        logger.info(
            "plan_checked valid=%s ram_available_gb=%s ram_budget_gb=%s experts_per_layer=%s",
            plan["planValid"],
            status["ramAvailableGb"],
            plan["ramBudgetGb"],
            plan["expertsPerLayer"],
        )
        return {**status, **plan}

    def start(self) -> dict[str, Any]:
        with self.change_lock:
            if self.running():
                return {"state": "running"}
            self.stop_llamacpp()
            plan = self.check()
            if not plan["planValid"]:
                raise AgentError(409, "INSUFFICIENT_RESOURCES")
            self.config.log_file.parent.mkdir(parents=True, exist_ok=True)
            log = self.config.log_file.open("wb")
            try:
                self._process = subprocess.Popen(
                    [
                        str(self.config.coli),
                        "serve",
                        "--model",
                        str(self.config.model),
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(self.config.serve_port),
                        "--ctx",
                        str(self.config.ctx),
                        "--gpu",
                        "auto",
                        "--auto-tier",
                        "--model-id",
                        self.config.model_id,
                        # The app calls from Docker with this Host header; Colibri's own
                        # DNS-rebinding guard answers 403 to any name it was not given.
                        "--allowed-host",
                        "host.docker.internal",
                        *(["--cap", str(plan["expertsPerLayer"])] if self.config.cap > 0 else []),
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    env=self._server_environment(),
                    cwd=self.config.colibri_dir,
                    creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
                )
            except OSError as exc:
                logger.error("start_failed type=%s", type(exc).__name__)
                raise AgentError(502, "START_FAILED") from None
            finally:
                log.close()
            logger.info("server_starting pid=%s", self._process.pid)
            return {"state": "starting"}

    # Qwen3.8 reads the prompt and computes the experts the GPU does not hold on the CPU, and
    # without OMP_NUM_THREADS the engine used 12 threads of the 32 here (24% CPU while reading a
    # prompt). Colibri's guide sets it to the physical core count.
    def _server_environment(self) -> dict[str, str]:
        environment = dict(os.environ)
        if self.config.threads > 0:
            environment["OMP_NUM_THREADS"] = str(self.config.threads)
        # Every report starts with the same system prompt (~3,000 tokens). Colibri keeps the prompts
        # it read in memory and reuses a shared beginning; on disk the store survives the stop that
        # a report with another model causes, so the next Colibri report skips that part again.
        environment["Q38_PREFIX_DISK"] = "1"
        environment["Q38_PREFIX_DIR"] = str(self.config.prefix_dir)
        # In RAM that store grows to a quarter of the free memory (2.5-3.4 GB here), outside the
        # memory Colibri plans for its experts; the reports reuse only the system prompt (a 250 MiB
        # checkpoint), so the rest goes to the experts.
        environment["COLI_PREFIX_STORE_MB"] = str(PREFIX_STORE_MIB)
        # The GPU computes the experts it holds; Colibri's own allowance is the free VRAM Windows
        # reports less 1 GiB, which here left 1.1 GB, 783 experts, beside the 8 GB trunk.
        vram_free, _ = vram_gb()
        self._colibri_vram_gb = None
        if vram_free is not None and vram_free > VRAM_HEADROOM_GB:
            self._colibri_vram_gb = round(vram_free - VRAM_HEADROOM_GB, 1)
            environment["CUDA_EXPERT_GB"] = f"{self._colibri_vram_gb:.1f}"
        if self.config.prefill_rows > 0:
            environment["Q38_PREFILL_BATCH_ROWS"] = str(self.config.prefill_rows)
            environment["Q38_PREFILL_WORKSPACE_MIB"] = str(
                max(
                    COLIBRI_PREFILL_WORKSPACE_MIB,
                    round(self.config.prefill_rows * PREFILL_WORKSPACE_MIB_PER_ROW),
                )
            )
        return environment

    def stop(self) -> dict[str, Any]:
        with self.change_lock:
            if self.healthy():
                self._request_graceful_stop()
            if self._process is not None and self._process.poll() is None:
                # coli.cmd starts Python, which starts the engine: the whole tree must go.
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(self._process.pid)],
                    capture_output=True,
                    timeout=COMMAND_TIMEOUT_SECONDS,
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                )
            self._process = None
            # A server started before this agent (by hand, or by an agent that restarted) is found
            # by its command line, which names this Colibri folder.
            if self.healthy():
                self._kill_orphans()
            deadline = time.monotonic() + STOP_WAIT_SECONDS
            while self.healthy():
                if time.monotonic() >= deadline:
                    raise AgentError(502, "STOP_FAILED")
                time.sleep(0.5)
            self._colibri_vram_gb = None
            logger.info("server_stopped")
            return {"state": "stopped"}

    # A server started before this agent (by hand, or by an agent that restarted) listens too.
    def llamacpp_running(self) -> bool:
        process = self._llamacpp
        return (process is not None and process.poll() is None) or _listening(
            self.config.llamacpp_port
        )

    def llamacpp_status(self) -> dict[str, Any]:
        healthy = _healthy(self.config.llamacpp_port)
        return {"running": healthy or self.llamacpp_running(), "healthy": healthy}

    # Colibri and the Ollama models on the GPU leave first. There is no memory test (decision D6 of
    # plan 2026-12-22): with too little RAM the server pages and is slow.
    def start_llamacpp(self) -> dict[str, Any]:
        with self.change_lock:
            if self.llamacpp_running():
                return {"state": "running"}
            if not self.config.llama_server.is_file() or not self.config.llamacpp_model.is_file():
                raise AgentError(502, "LLAMACPP_NOT_INSTALLED")
            if self.running():
                self.stop()
            _evict_ollama(set(), ram=False, vram=True, wait=True)
            release_wsl_cache()
            self._vram_before_llamacpp = gpu_usage()["vramUsedGb"]
            self.config.llamacpp_log_file.parent.mkdir(parents=True, exist_ok=True)
            log = self.config.llamacpp_log_file.open("wb")
            try:
                self._llamacpp = subprocess.Popen(
                    llamacpp_command(self.config),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    cwd=self.config.llamacpp_dir,
                    creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
                )
            except OSError as exc:
                logger.error("llamacpp_start_failed type=%s", type(exc).__name__)
                raise AgentError(502, "LLAMACPP_START_FAILED") from None
            finally:
                log.close()
            _run_at_full_speed(self._llamacpp.pid)
            logger.info("llamacpp_starting pid=%s", self._llamacpp.pid)
            return {"state": "starting"}

    # llama-server keeps no state to save, so it is ended at once; Windows frees its memory with it.
    def stop_llamacpp(self) -> dict[str, Any]:
        with self.change_lock:
            if not self.llamacpp_running():
                return {"state": "stopped"}
            if self._llamacpp is not None and self._llamacpp.poll() is None:
                self._llamacpp.kill()
            self._llamacpp = None
            if _listening(self.config.llamacpp_port):
                self._kill_under(self.config.llamacpp_dir)
            deadline = time.monotonic() + STOP_WAIT_SECONDS
            while _listening(self.config.llamacpp_port):
                if time.monotonic() >= deadline:
                    raise AgentError(502, "LLAMACPP_STOP_FAILED")
                time.sleep(0.5)
            self._vram_before_llamacpp = None
            logger.info("llamacpp_stopped")
            return {"state": "stopped"}

    # What the local models hold right now, for the app's window of loaded models; reads only,
    # so it takes no lock. Ollama's own split is exact. Colibri's and llama.cpp's are estimates:
    # Windows gives no GPU memory per process. Colibri's VRAM is the allowance this agent gave it,
    # llama.cpp's what the GPU holds more than before its start; their RAM is the engine's working
    # set. For a server this agent did not start the VRAM is not known.
    def models(self) -> dict[str, Any]:
        ollama: list[dict[str, Any]] = []
        try:
            for item in _ollama_json("/api/ps").get("models") or []:
                ollama.append(
                    {
                        "name": str(item["name"]),
                        "size": int(item.get("size") or 0),
                        "sizeVram": int(item.get("size_vram") or 0),
                    }
                )
        except (OSError, ValueError, KeyError, TypeError):
            # A stopped Ollama holds no model; a reply it cannot parse is reported as none too.
            ollama = []
        healthy = self.healthy()
        starting = self._process is not None and self._process.poll() is None
        colibri: dict[str, Any] | None = None
        if healthy or starting:
            colibri = {
                "loading": not healthy,
                "ramGb": process_memory_gb(COLIBRI_ENGINE_IMAGE),
                "vramGb": self._colibri_vram_gb,
            }
        gpu = gpu_usage()
        llamacpp: dict[str, Any] | None = None
        if self.llamacpp_running():
            used, before = gpu["vramUsedGb"], self._vram_before_llamacpp
            llamacpp = {
                "loading": not _healthy(self.config.llamacpp_port),
                "ramGb": process_memory_gb(LLAMACPP_ENGINE_IMAGE),
                "vramGb": None
                if used is None or before is None
                else round(max(used - before, 0.0), 1),
            }
        ram_used, ram_total = ram_usage_gb()
        return {
            "ollama": ollama,
            "colibri": colibri,
            "llamacpp": llamacpp,
            **gpu,
            "ramUsedGb": ram_used,
            "ramTotalGb": ram_total,
        }

    # The request `coli stop` makes; the forced stop above remains for a server that ignores it.
    def _request_graceful_stop(self) -> None:
        request = Path(tempfile.gettempdir()) / f"coli-serve-{self.config.serve_port}.stop"
        try:
            request.write_text(f"{os.getpid()}\n", encoding="ascii")
        except OSError:
            return
        started = time.monotonic()
        while time.monotonic() - started < GRACEFUL_STOP_SECONDS and (
            self._process.poll() is None if self._process is not None else self.healthy()
        ):
            time.sleep(0.5)
        # Not taken (a server that does not watch for it) must not stop the next one at its start.
        request.unlink(missing_ok=True)
        logger.info("graceful_stop seconds=%.1f", time.monotonic() - started)

    def ollama_running(self) -> bool:
        try:
            with urllib.request.urlopen(
                f"{OLLAMA_BASE_URL}/api/version", timeout=HEALTH_TIMEOUT_SECONDS
            ) as reply:
                return reply.status == 200
        except (urllib.error.URLError, OSError, ValueError):
            return False

    # A vLLM server exits on startup when it cannot allocate its share of the GPU, and an Ollama
    # report with another model needs it too, so the orchestrator and the app ask for this first.
    # The model that embeds questions runs on the CPU (size_vram 0) and stays loaded, unless
    # every_model asks for it too: the app's fallback before Colibri, when Ollama could not be
    # stopped. An Ollama that does not answer holds nothing that could be released through it, so
    # it is skipped; models still loaded after the wait are refused.
    def unload_ollama(self, every_model: bool = False) -> dict[str, Any]:
        with self.change_lock:
            try:
                models = _ollama_models(every_model)
                for model in models:
                    _ollama_json("/api/generate", {"model": model, "keep_alive": 0})
                deadline = time.monotonic() + OLLAMA_UNLOAD_SECONDS
                remaining = models
                while remaining:
                    if time.monotonic() >= deadline:
                        logger.error("ollama_unload_timeout models=%s", ",".join(remaining))
                        raise AgentError(409, "OLLAMA_GPU_BUSY")
                    time.sleep(OLLAMA_POLL_SECONDS)
                    remaining = _ollama_models(every_model)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logger.warning("ollama_unload_skipped type=%s", type(exc).__name__)
                return {"state": "skipped"}
            logger.info(
                "ollama_unloaded every_model=%s models=%s", every_model, ",".join(models) or "none"
            )
            return {"state": "free", "unloaded": models}

    # One model leaves Ollama, whatever memory it holds: the app's classifier, after the last call
    # of a message. Ollama unloads it once its requests end; nothing waits for that. An Ollama
    # that does not answer holds nothing to release.
    def release_ollama(self, model: str) -> dict[str, Any]:
        with self.change_lock:
            try:
                _ollama_json("/api/generate", {"model": model, "keep_alive": 0})
            except urllib.error.HTTPError as exc:
                logger.warning("ollama_release_failed model=%s status=%s", model, exc.code)
                return {"state": "skipped"}
            except (OSError, ValueError) as exc:
                logger.warning("ollama_release_skipped model=%s type=%s", model, type(exc).__name__)
                return {"state": "skipped"}
            logger.info("ollama_released model=%s", model)
            return {"state": "released"}

    # Ollama keeps its server and every model runner in this process tree; a Colibri report needs
    # their RAM. The reply says whether it ran, so the app restarts it only in that case.
    def stop_ollama(self) -> dict[str, Any]:
        with self.change_lock:
            was_running = self.ollama_running()
            self._kill_under(self.config.ollama_dir)
            deadline = time.monotonic() + STOP_WAIT_SECONDS
            while self.ollama_running():
                if time.monotonic() >= deadline:
                    raise AgentError(502, "OLLAMA_STOP_FAILED")
                time.sleep(0.5)
            logger.info("ollama_stopped was_running=%s", was_running)
            return {"state": "stopped", "wasRunning": was_running}

    # Started through Explorer, as a click would: the tray app then reads the user's OLLAMA_*
    # variables and does not belong to this agent, so restarting the agent leaves it running.
    # A loaded Colibri is stopped first: Ollama's models need the RAM and VRAM it holds, and beside
    # them Windows paged Colibri out entirely while it sat idle (2026-11-26).
    def start_ollama(self) -> dict[str, Any]:
        if self.running():
            self.stop()
        with self.change_lock:
            if self.ollama_running():
                return {"state": "running"}
            app = self.config.ollama_dir / "ollama app.exe"
            if not app.is_file():
                raise AgentError(502, "OLLAMA_NOT_INSTALLED")
            try:
                subprocess.Popen(
                    ["explorer.exe", str(app)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                )
            except OSError as exc:
                logger.error("ollama_start_failed type=%s", type(exc).__name__)
                raise AgentError(502, "OLLAMA_START_FAILED") from None
            deadline = time.monotonic() + OLLAMA_START_SECONDS
            while not self.ollama_running():
                if time.monotonic() >= deadline:
                    raise AgentError(504, "OLLAMA_START_TIMEOUT")
                time.sleep(1.0)
            logger.info("ollama_started")
            return {"state": "running"}

    # The app's only way to load a model in Ollama. Colibri's model leaves first (the agent itself
    # stays): the Ollama model needs the RAM and VRAM it holds. A stopped Ollama is started, then
    # the model is loaded with the options its requests use, so Ollama does not load it again for
    # them. One model per memory: the Ollama models in the memory it needs leave first, except
    # `protect` (see _evict_ollama). A model already loaded is left as it is, and so is Colibri.
    def load_ollama(self, request: OllamaLoad) -> dict[str, Any]:
        try:
            if self.ollama_running() and request.model in _ollama_models(every_model=True):
                return {"state": "loaded"}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if self.running():
            self.stop()
        self.start_ollama()
        payload: dict[str, Any] = {"model": request.model, "options": request.options}
        if request.keep_alive is not None:
            payload["keep_alive"] = request.keep_alive
        if request.api == "embed":
            payload["input"] = []
        keep = {
            *_names(request.model),
            *(name for item in request.protect for name in _names(item)),
        }
        # Where Ollama will put it: num_gpu 0 keeps a model on the CPU, anything else goes to the
        # GPU first. The models in that memory leave before it loads.
        on_cpu = request.options.get("num_gpu") == 0
        started = time.monotonic()
        with self.change_lock:
            if not on_cpu:
                self.stop_llamacpp()
            _evict_ollama(keep, ram=on_cpu, vram=not on_cpu, wait=True)
            try:
                _ollama_json(f"/api/{request.api}", payload, OLLAMA_LOAD_TIMEOUT_SECONDS)
            except urllib.error.HTTPError as exc:
                logger.error("ollama_load_failed model=%s status=%s", request.model, exc.code)
                if exc.code == 404:
                    raise AgentError(404, "OLLAMA_MODEL_NOT_FOUND") from None
                raise AgentError(502, "OLLAMA_LOAD_FAILED") from None
            except (OSError, ValueError) as exc:
                logger.error(
                    "ollama_load_failed model=%s type=%s", request.model, type(exc).__name__
                )
                raise AgentError(502, "OLLAMA_LOAD_FAILED") from None
            # A GPU model that did not fit spills into RAM: the models there leave too.
            if not on_cpu and _ollama_placements().get(request.model, (False, False))[0]:
                _evict_ollama(keep, ram=True, vram=False, wait=False)
        logger.info(
            "ollama_model_loaded model=%s api=%s seconds=%.1f",
            request.model,
            request.api,
            time.monotonic() - started,
        )
        return {"state": "loaded"}

    def _kill_under(self, folder: Path) -> None:
        quoted = str(folder).replace("'", "''")
        script = (
            "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and "
            f"$_.ExecutablePath.StartsWith('{quoted}\\', 'OrdinalIgnoreCase') }} | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )

    def _kill_orphans(self) -> None:
        folder = str(self.config.colibri_dir).replace("'", "''")
        script = (
            "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and "
            f"$_.CommandLine.Contains('{folder}') -and "
            "$_.Name -in 'python.exe','cmd.exe','qwen38.exe' } | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )


class AgentError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# Windows process access for a build this agent did not start.
_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WAIT_OBJECT_0 = 0
_INFINITE = 0xFFFFFFFF


class _AdoptedBuild:
    """A build an earlier agent started before it was restarted: waited on through a process
    handle, with the same `pid`, `poll()` and `wait()` as the Popen of a build this agent starts."""

    def __init__(self, pid: int, handle: int) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self._handle = handle
        self._lock = threading.Lock()

    @staticmethod
    def open(pid: int) -> _AdoptedBuild | None:
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        build = _AdoptedBuild(pid, handle)
        return None if build.poll() is not None else build

    def poll(self) -> int | None:
        with self._lock:
            if self.returncode is None and self._wait(0) == _WAIT_OBJECT_0:
                self._finish()
            return self.returncode

    def wait(self) -> int:
        self._wait(_INFINITE)
        with self._lock:
            if self.returncode is None:
                self._finish()
            return int(self.returncode or 0)

    def _wait(self, milliseconds: int) -> int:
        return int(
            ctypes.windll.kernel32.WaitForSingleObject(ctypes.c_void_p(self._handle), milliseconds)
        )

    # Under the lock, once: the exit code, then the handle is closed.
    def _finish(self) -> None:
        code = ctypes.c_ulong()
        kernel32 = ctypes.windll.kernel32
        kernel32.GetExitCodeProcess(ctypes.c_void_p(self._handle), ctypes.byref(code))
        kernel32.CloseHandle(ctypes.c_void_p(self._handle))
        self.returncode = int(code.value)


# Whether the process runs this module of the repository (a process id the job file names may have
# been reused after the build ended).
def _runs_module(pid: int, module: str) -> bool:
    script = (
        f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine "
        f"-match '{re.escape(module)}'"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.stdout.strip() == "True"


class KnowledgeJobs:
    """The app's knowledge build on this host (plan 2026-11-27, 5.4b): the admin's pool of levels,
    one level's process at a time, in the order the levels build on each other. A pool that is off
    only holds its levels: nothing runs, and it counts as no learning. Switched on, it runs them in
    turn and goes off when it is empty, when a level fails or when the admin stops it; the last two
    keep its levels. A stop or a pause is the stop file, so the build ends between requests and
    keeps its progress; a pause (a local report needs the GPU) keeps the level at work until resume.

    The state lives in this process only: the database keeps each run's progress, and an agent
    restarted mid-build takes the running build over from the job file (`adopt`), losing only the
    levels that waited; a build started by hand stays one the app reports as external. Nothing here
    waits for the build to exit, because the orchestrator relays these calls while the build itself
    asks it to stop its servers.
    """

    def __init__(self, repo_dir: Path, python: Path, log_file: Path) -> None:
        self.repo_dir = repo_dir
        self.python = python
        self.log_file = log_file
        self._lock = threading.Lock()
        # The source ingestion, which shares this lock: the two exclude each other (decision D10).
        self.ingest = IngestJobs(repo_dir, python, self._lock, lambda: self._busy())
        self._process: subprocess.Popen[bytes] | _AdoptedBuild | None = None
        # The level of the running process, or the one a pause keeps for resume.
        self._level: str | None = None
        # The pool's levels that wait, and whether the pool is on.
        self._queue: list[str] = []
        self._on = False
        # The admin arranged the waiting levels by hand: they keep that order instead of the
        # default one until the pool is empty.
        self._manual = False
        # The running level is stopping for the admin: it goes back among the waiting ones, unless it
        # was taken out of the pool.
        self._stopping = False
        self._leaving = False
        # A local report holds the GPU: nothing starts until resume.
        self._paused = False
        # The dreams' loop is stopping to give its place to the levels started after it (D5):
        # when it exits, it goes back to the end of the queue.
        self._yielding = False
        self._last: dict[str, Any] | None = None
        # The admin confirmed that the facts may withdraw the sources of the fragments that left the
        # index; passed to the next facts process only (the run remembers it on its resumes).
        self._confirm_removal = False
        # What ranks the links' hypotheses (`--ranking`), as of the last time the links joined the
        # pool.
        self._ranking = RANKINGS[0]
        # The dataset size (`--size N`) of the pool's levels; a level without one runs on all its data.
        self._sizes: dict[str, int] = {}
        # The pool's levels that check their hypotheses' studies (`--studies`).
        self._studies: set[str] = set()
        # The admin's "shut the computer down when the pool ends": it matters only when the pool ends
        # by itself, with its last level finished or with a failed one; never at the admin's stop.
        # Kept as it is while the countdown runs, so unticking it cancels the shutdown.
        self._shutdown = False
        self._shutdown_at: float | None = None
        self._shutdown_timer: threading.Timer | None = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

    # The admin's checkbox, changed at any time: before the pool starts, while it runs or while the
    # countdown counts down.
    def set_shutdown(self, wanted: bool) -> dict[str, Any]:
        with self._lock:
            self._shutdown = wanted
            if not wanted:
                self._cancel_shutdown()
            logger.info("knowledge_shutdown_wanted wanted=%s", wanted)
            return self._snapshot()

    # Under the lock.
    def _cancel_shutdown(self) -> None:
        if self._shutdown_timer is not None:
            self._shutdown_timer.cancel()
            self._shutdown_timer = None
        self._shutdown_at = None

    # Under the lock: the pool has ended (its last build exited, so everything it wrote is published)
    # and the admin keeps `LEARNING_SHUTDOWN_COUNTDOWN_SECONDS` to prevent the shutdown in the page.
    def _begin_shutdown_countdown(self) -> None:
        self._cancel_shutdown()
        self._shutdown_at = time.monotonic() + LEARNING_SHUTDOWN_COUNTDOWN_SECONDS
        timer = threading.Timer(LEARNING_SHUTDOWN_COUNTDOWN_SECONDS, self._shut_down_now)
        timer.daemon = True
        self._shutdown_timer = timer
        timer.start()
        logger.info("knowledge_shutdown_countdown seconds=%s", LEARNING_SHUTDOWN_COUNTDOWN_SECONDS)

    # Work started during the countdown (a level, or an ingestion) prevents the shutdown too.
    def _shut_down_now(self) -> None:
        with self._lock:
            ready = (
                self._shutdown
                and self._shutdown_at is not None
                and not self._busy()
                and not self.ingest.running()
            )
            self._cancel_shutdown()
            self._shutdown = False
        if ready:
            _shut_down_windows("medicina-naturista: invatarea s-a terminat")
        else:
            logger.info("knowledge_shutdown_dropped")

    # Under the lock: a level runs, stops, is kept by a pause or waits in a pool that is on. A pool
    # that is off only holds its levels, so it keeps nothing else from running.
    def _busy(self) -> bool:
        return (
            self._process is not None or self._level is not None or (self._on and bool(self._queue))
        )

    # Under the lock: the pool's levels, the one at work first, then the others in their order.
    def _pool(self) -> list[str]:
        working = self._level is not None and not self._leaving
        return [*((self._level,) if working and self._level is not None else ()), *self._queue]

    # An agent restarted while a build runs (its logon task restarts it after a crash, or the admin
    # restarted it) takes that build over from the job file its predecessor wrote: the app shows
    # the level running or stopping instead of a build started from a terminal, a stop or a pause
    # reaches it as before, and its exit code moves the pool on. The levels that waited and the sizes
    # were the earlier agent's and are lost. A stale job file (the build gone, its id reused) is
    # removed.
    def adopt(self) -> None:
        job = _read_job_file()
        if job is None:
            return
        pid, level = job
        module = "scripts.build_knowledge"
        build = _AdoptedBuild.open(pid) if _runs_module(pid, module) else None
        if build is None:
            _clear_job_file()
            return
        reason = _stop_reason()
        with self._lock:
            self._process, self._level = build, level
            self._stopping = reason == "stop"
            self._on = not self._stopping
            self._yielding = reason == "yield"
            self._paused = reason == "pause"
        logger.info("knowledge_adopted level=%s pid=%s stop=%s", level, pid, reason or "none")
        threading.Thread(
            target=self._watch, args=(build, level), name=f"knowledge-{level}", daemon=True
        ).start()

    def _snapshot(self) -> dict[str, Any]:
        return {
            "level": self._level,
            "active": self._process is not None and self._process.poll() is None,
            "stopping": self._stopping,
            # A pool that is off waits for nothing, whatever a local report does.
            "paused": self._paused and self._busy(),
            # What will run by itself after the level at work: nothing while the pool is off.
            "queue": list(self._queue) if self._on else [],
            "pool": self._pool(),
            "poolOn": self._on,
            "sizes": {level: self._sizes[level] for level in _ordered(self._sizes)},
            "last": dict(self._last) if self._last is not None else None,
            "shutdown": self._shutdown,
            "shutdownSeconds": max(0, round(self._shutdown_at - time.monotonic()))
            if self._shutdown_at is not None
            else None,
        }

    # `levels` join the pool, each with the dataset size chosen for it (`sizes`; without one, all its
    # data); with `run` the pool is also switched on. Levels that join a pool already on take their
    # place in its order. `paused` says whether a local report runs right now, so the pool waits for
    # its end instead of taking the GPU from it. A stopping level started again simply goes on (if
    # the build already saw the stop, it is started again when it exits).
    def start(
        self,
        levels: tuple[str, ...],
        paused: bool,
        confirm_removal: bool = False,
        sizes: dict[str, int] | None = None,
        ranking: str = RANKINGS[0],
        run: bool = True,
        studies: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        with self._lock:
            if run and self.ingest.running():
                raise AgentError(409, "INGEST_RUNNING")
            # New work ends a countdown.
            self._cancel_shutdown()
            if run:
                self._paused = paused
            self._add(levels, sizes or {}, confirm_removal, ranking, studies)
            if run:
                self._on = bool(self._pool())
                if self._stopping and not self._leaving:
                    self._stopping = False
                    _clear_stop_file()
            self._make_way()
            self._advance()
            self._forget_sizes()
            return self._snapshot()

    # Under the lock. The level at work keeps the size and the studies choice it was started with;
    # taken out and added again before it ended, it stays in the pool.
    def _add(
        self,
        levels: tuple[str, ...],
        sizes: dict[str, int],
        confirm_removal: bool,
        ranking: str,
        studies: tuple[str, ...],
    ) -> None:
        if RANKING_LEVEL in levels:
            self._ranking = ranking
        if confirm_removal and FACTS_LEVEL in levels:
            self._confirm_removal = True
        for level in levels:
            if level == self._level:
                if self._leaving:
                    self._leaving = False
                    if self._on:
                        self._stopping = False
                        _clear_stop_file()
                continue
            if level in sizes:
                self._sizes[level] = sizes[level]
            else:
                self._sizes.pop(level, None)
            if level in studies:
                self._studies.add(level)
            else:
                self._studies.discard(level)
            self._enqueue(level)

    # Under the lock: a level takes its place among the waiting ones. In an order the admin arranged,
    # one that joins goes after the others (one already waiting stays where it is) and one that leaves
    # its work (`first`) goes in front; the dreams' loop is always last.
    def _enqueue(self, level: str, first: bool = False) -> None:
        if not self._manual:
            self._queue = _ordered({*self._queue, level})
            return
        if level in self._queue and not first:
            return
        queue = [item for item in self._queue if item != level]
        queue.insert(0 if first else len(queue), level)
        self._queue = sorted(queue, key=lambda item: item == LOOP_LEVEL)

    # The admin arranged the waiting levels: `levels` first, in that order, then any that joined
    # meanwhile. The level at work keeps its place and the dreams' loop stays last.
    def reorder(self, levels: tuple[str, ...]) -> dict[str, Any]:
        with self._lock:
            named = [level for level in levels if level in self._queue]
            rest = [level for level in self._queue if level not in named]
            self._queue = sorted([*named, *rest], key=lambda level: level == LOOP_LEVEL)
            self._manual = bool(self._queue)
            logger.info("knowledge_reordered pool=%s", self._pool())
            return self._snapshot()

    # Under the lock: the dreams' loop gives its place to whatever else waits (D5). Running, it
    # ends its iteration, then waits last; kept by a pause, it goes last right away.
    def _make_way(self) -> None:
        others = self._on and bool(self._queue)
        if self._level != LOOP_LEVEL or not others or self._stopping or self._yielding:
            return
        if self._process is not None:
            self._yielding = True
            _write_stop_file("yield")
            logger.info("knowledge_yield level=%s for=%s", LOOP_LEVEL, self._queue)
        else:
            self._level = None
            self._enqueue(LOOP_LEVEL)

    # Under the lock: the sizes and studies choices of the levels no longer in the pool, and the
    # admin's order of a pool that emptied.
    def _forget_sizes(self) -> None:
        kept = {*self._queue, *((self._level,) if self._level is not None else ())}
        self._sizes = {level: size for level, size in self._sizes.items() if level in kept}
        self._studies &= kept
        if not self._pool():
            self._manual = False

    # The admin switches the pool off: the level at work stops with its progress saved and every level
    # stays in the pool. With no build of this agent it stops one run by hand, or left by an earlier
    # agent: that build watches the same file.
    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._on = False
            if self._process is None:
                if self._level is not None:
                    self._enqueue(self._level, first=True)
                    self._level = None
                else:
                    _write_stop_file()
            else:
                self._stopping = True
                self._yielding = False
                _write_stop_file()
            logger.info("knowledge_pool_off pool=%s", self._pool())
            return self._snapshot()

    # The admin takes levels out of the pool; None: all that wait. The level at work, when named,
    # stops with its progress saved, and the pool goes on with the next one.
    def remove(self, levels: tuple[str, ...] | None) -> dict[str, Any]:
        with self._lock:
            named = set(self._queue if levels is None else levels)
            self._queue = [level for level in self._queue if level not in named]
            if FACTS_LEVEL in named:
                self._confirm_removal = False
            if levels is not None and self._level in named:
                if self._process is not None:
                    self._stopping = self._leaving = True
                    self._yielding = False
                    _write_stop_file()
                else:
                    self._level = None
            if not self._pool():
                self._on = False
            self._forget_sizes()
            logger.info("knowledge_removed levels=%s", ",".join(_ordered(named)))
            return self._snapshot()

    # The admin's answer "retry" to a links build that waits for GPU memory (its KGE training):
    # the build measures again. A build that does not wait ignores the file.
    def retry(self) -> dict[str, Any]:
        with self._lock:
            try:
                knowledge_retry_file().write_text(f"retry\n{os.getpid()}\n", encoding="ascii")
            except OSError as exc:
                logger.error("knowledge_retry_file_failed type=%s", type(exc).__name__)
                raise AgentError(500, "KNOWLEDGE_RETRY_FAILED") from None
            logger.info("knowledge_retry level=%s", self._level)
            return self._snapshot()

    # Before a local report. "pausing": the build is finishing its requests in flight (the app
    # polls GET /knowledge until it is no longer active); "paused": already waiting; "idle":
    # nothing to pause. `force` ends the process tree at once, for a build that does not stop in
    # time; its run stays "running" in the database and the next start continues it.
    def pause(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._process is None:
                waiting = self._paused and self._busy()
                return {**self._snapshot(), "state": "paused" if waiting else "idle"}
            self._paused = True
            if force:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(self._process.pid)],
                    capture_output=True,
                    timeout=COMMAND_TIMEOUT_SECONDS,
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                )
                logger.warning("knowledge_killed level=%s", self._level)
                return {**self._snapshot(), "state": "killed"}
            _write_stop_file("pause")
            logger.info("knowledge_pausing level=%s", self._level)
            return {**self._snapshot(), "state": "pausing"}

    # After the local report. A build still finishing its pause is let go on: the stop file is
    # removed, and if the build had already seen it, it is started again when it exits.
    def resume(self) -> dict[str, Any]:
        with self._lock:
            if self._paused:
                self._paused = False
                if self._process is not None and not self._stopping:
                    _clear_stop_file()
                self._advance()
                logger.info("knowledge_resumed level=%s", self._level)
            return self._snapshot()

    # Under the lock. The next level starts only when no process of this agent is left (the watch
    # thread clears it), so a level that is exiting is never started twice. A level kept by a pause
    # goes on, then come the levels of the pool if it is on.
    def _advance(self) -> None:
        if self._paused or self._process is not None:
            return
        if self._level is None:
            if not (self._on and self._queue):
                return
            self._level = self._queue.pop(0)
        self._launch(self._level)

    # Under the lock: the level at work leaves its place. `back`: it stays in the pool, to be run again.
    def _leave(self, back: bool) -> None:
        if back and self._level is not None:
            self._enqueue(self._level, first=True)
        self._level = None

    def _launch_failed(self, code: str) -> AgentError:
        self._leave(back=True)
        self._on = False
        return AgentError(502, code)

    def _launch(self, level: str) -> None:
        if not self.python.is_file():
            logger.error("knowledge_python_missing path=%s", self.python)
            raise self._launch_failed("KNOWLEDGE_PYTHON_MISSING")
        _clear_stop_file()
        command = [
            str(self.python),
            "-m",
            "scripts.build_knowledge",
            "--level",
            SAFETY_LEVEL if level == WARNINGS_JOB else level,
            "--stop-file",
            str(knowledge_stop_file()),
        ]
        if level == FACTS_LEVEL and self._confirm_removal:
            command.append("--confirm-removal")
        if level == WARNINGS_JOB:
            command.append("--caution")
        if level == RANKING_LEVEL and self._ranking != RANKINGS[0]:
            command += ["--ranking", self._ranking]
        if level in self._studies:
            command.append("--studies")
        if level in self._sizes and level != WARNINGS_JOB:
            command += ["--size", str(self._sizes[level])]
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(self.repo_dir / "src")
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONIOENCODING"] = "utf-8"
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with self.log_file.open("ab") as log:
                log.write(f"\n=== knowledge level {level} started {_utc_now()} ===\n".encode())
                log.flush()
                process = subprocess.Popen(
                    command,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    cwd=self.repo_dir,
                    env=environment,
                    creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
                )
        except OSError as exc:
            logger.error("knowledge_start_failed level=%s type=%s", level, type(exc).__name__)
            raise self._launch_failed("KNOWLEDGE_START_FAILED") from None
        self._process, self._stopping = process, False
        _write_job_file(process.pid, level)
        if level == FACTS_LEVEL:
            self._confirm_removal = False
        logger.info("knowledge_started level=%s pid=%s", level, process.pid)
        threading.Thread(
            target=self._watch, args=(process, level), name=f"knowledge-{level}", daemon=True
        ).start()

    def _watch(self, process: subprocess.Popen[bytes] | _AdoptedBuild, level: str) -> None:
        code = process.wait()
        with self._lock:
            if self._process is not process:
                return
            self._process = None
            _clear_job_file()
            # The admin's stop wins over a pause that ended the same process.
            if self._stopping:
                outcome = "stopped"
                # A level that finished before it saw the stop has nothing left to run again (the
                # dreams' loop never finishes).
                finished = code == 0 and level != LOOP_LEVEL
                self._leave(back=not self._leaving and not finished)
            elif self._yielding:
                # The loop gave its place: the levels that joined meanwhile run first (D5).
                outcome = "yielded"
                self._leave(back=True)
            elif self._paused:
                outcome = "paused"
            elif code == KNOWLEDGE_STOPPED_EXIT:
                # A pause lifted after the build had seen the stop file: the level goes on.
                outcome = "resumed"
            elif code == 0:
                outcome = "completed"
                self._leave(back=False)
            else:
                # The pool stops and keeps the failed level, with everything that waited after it.
                outcome = "failed"
                self._on = False
                self._leave(back=True)
            if not self._pool():
                self._on = False
            self._stopping = False
            self._leaving = False
            self._yielding = False
            if outcome not in ("resumed", "yielded"):
                self._last = {
                    "level": level,
                    "outcome": outcome,
                    "exitCode": code,
                    "error": self._error_code() if outcome == "failed" else None,
                    "log": self._log_section(level) if outcome == "failed" else None,
                    "finishedUtc": _utc_now(),
                }
            logger.info("knowledge_exited level=%s code=%s outcome=%s", level, code, outcome)
            try:
                self._advance()
            except AgentError as exc:
                self._last = {
                    "level": level,
                    "outcome": "failed",
                    "exitCode": None,
                    "error": exc.code,
                    "finishedUtc": _utc_now(),
                }
            self._forget_sizes()
            # The pool ended by itself: its last level finished, or one failed and stopped it.
            if self._shutdown and outcome in ("completed", "failed") and not self._busy():
                self._begin_shutdown_countdown()

    # What this process wrote since the line that announced it (its traceback included, stderr goes
    # to the same log), without the secrets of the environment: the admin's error window shows it
    # for a failure that came before the build could record one in its run.
    def _log_section(self, level: str) -> str | None:
        return _log_section(self.log_file, f"=== knowledge level {level} started")

    # The last error code the build wrote, never its text (which may quote the corpus).
    def _error_code(self) -> str | None:
        try:
            with self.log_file.open("rb") as log:
                log.seek(0, os.SEEK_END)
                log.seek(max(0, log.tell() - KNOWLEDGE_LOG_TAIL_BYTES))
                tail = log.read().decode("utf-8", errors="replace")
        except OSError:
            return None
        codes = _KNOWLEDGE_ERROR_RE.findall(tail)
        return codes[-1] if codes else None


# What a process wrote to its log since the last line that starts with `marker`, without the secrets
# of the environment.
def _log_section(path: Path, marker: str) -> str | None:
    try:
        with path.open("rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - KNOWLEDGE_LOG_SECTION_BYTES))
            text = log.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    start = text.rfind(marker)
    lines = (text[start:] if start >= 0 else text).splitlines()[-KNOWLEDGE_LOG_SECTION_LINES:]
    section = _URL_PASSWORD_RE.sub(r"\1***@", "\n".join(lines))
    for name, value in os.environ.items():
        if _SECRET_NAME_RE.search(name) and len(value) >= 4:
            section = section.replace(value, "***")
    return section


class IngestJobs:
    """The app's source ingestion on this host: the process of one batch at a time. Its progress and
    its errors are in the batch's state file; here are only the process, its stop and, for one that
    died, its exit code and the end of its log."""

    def __init__(
        self, repo_dir: Path, python: Path, lock: threading.Lock, knowledge_busy: Callable[[], bool]
    ) -> None:
        self.repo_dir = repo_dir
        self.python = python
        self._lock = lock
        self._knowledge_busy = knowledge_busy
        self._process: subprocess.Popen[bytes] | _AdoptedBuild | None = None
        self._batch: str | None = None
        # A new name for every start, so a stop meant for an earlier process reaches no other.
        self._stop_file: Path | None = None
        self._stopping = False
        self._last: dict[str, Any] | None = None

    # Under the lock shared with the knowledge jobs.
    def running(self) -> bool:
        return self._process is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

    def _snapshot(self) -> dict[str, Any]:
        return {
            "batch": self._batch,
            "active": self._process is not None,
            "stopping": self._stopping,
            "last": dict(self._last) if self._last is not None else None,
            "repoDir": str(self.repo_dir),
        }

    def _folder(self, batch: str) -> Path:
        return self.repo_dir / INGEST_DIR / batch

    def start(self, batch: str) -> dict[str, Any]:
        with self._lock:
            if self._process is not None:
                raise AgentError(409, "INGEST_RUNNING")
            if self._knowledge_busy():
                raise AgentError(409, "KNOWLEDGE_RUNNING")
            folder = self._folder(batch)
            if not (folder / "batch.json").is_file():
                raise AgentError(404, "INGEST_BATCH_MISSING")
            if not self.python.is_file():
                logger.error("ingest_python_missing path=%s", self.python)
                raise AgentError(502, "INGEST_PYTHON_MISSING")
            stop_file = folder / f"stop-{time.time_ns()}"
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(self.repo_dir / "src")
            environment["PYTHONUNBUFFERED"] = "1"
            environment["PYTHONIOENCODING"] = "utf-8"
            try:
                with (folder / INGEST_LOG_NAME).open("ab") as log:
                    log.write(f"\n=== ingestion {batch} started {_utc_now()} ===\n".encode())
                    log.flush()
                    process = subprocess.Popen(
                        [
                            str(self.python),
                            "-m",
                            "scripts.ingest_sources",
                            "--batch",
                            batch,
                            "--root",
                            str(self.repo_dir / INGEST_DIR),
                            "--stop-file",
                            str(stop_file),
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL,
                        cwd=self.repo_dir,
                        env=environment,
                        creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
                    )
            except OSError as exc:
                logger.error("ingest_start_failed batch=%s type=%s", batch, type(exc).__name__)
                raise AgentError(502, "INGEST_START_FAILED") from None
            self._follow(process, batch, stop_file)
            _write_ingest_job(process.pid, batch, stop_file)
            logger.info("ingest_started batch=%s pid=%s", batch, process.pid)
            return self._snapshot()

    # Under the lock (or before the agent serves): the process is the one this agent answers for.
    def _follow(
        self, process: subprocess.Popen[bytes] | _AdoptedBuild, batch: str, stop_file: Path
    ) -> None:
        self._process, self._batch, self._stop_file = process, batch, stop_file
        self._stopping = stop_file.exists()
        self._last = None
        threading.Thread(target=self._watch, args=(process,), name="ingest", daemon=True).start()

    # A process an earlier agent started (the logon task restarts the agent after a crash).
    def adopt(self) -> None:
        job = _read_ingest_job()
        if job is None:
            return
        pid, batch, stop_file = job
        module = "scripts.ingest_sources"
        process = _AdoptedBuild.open(pid) if _runs_module(pid, module) else None
        if process is None:
            _clear_ingest_job()
            # It ended while no agent watched it.
            save_merged_pdfs(self.repo_dir, self._folder(batch))
            return
        with self._lock:
            self._follow(process, batch, stop_file)
        logger.info("ingest_adopted batch=%s pid=%s", batch, pid)

    # The process sees the file between two pages or segments, writes its state and exits.
    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._process is not None and self._stop_file is not None:
                try:
                    self._stop_file.write_text(f"stop\n{os.getpid()}\n", encoding="ascii")
                except OSError as exc:
                    logger.error("ingest_stop_file_failed type=%s", type(exc).__name__)
                    raise AgentError(500, "INGEST_STOP_FAILED") from None
                self._stopping = True
                logger.info("ingest_stop batch=%s", self._batch)
            return self._snapshot()

    def _watch(self, process: subprocess.Popen[bytes] | _AdoptedBuild) -> None:
        code = process.wait()
        # Before the agent tells anyone the process ended: no new attempt writes the state meanwhile.
        if self._process is process and self._batch:
            save_merged_pdfs(self.repo_dir, self._folder(self._batch))
        with self._lock:
            if self._process is not process:
                return
            batch = self._batch or ""
            outcome = (
                "completed"
                if code == 0
                else "stopped"
                if code == INGEST_STOPPED_EXIT and self._stopping
                else "failed"
            )
            self._last = {
                "batch": batch,
                "outcome": outcome,
                "exitCode": code,
                "log": _log_section(self._folder(batch) / INGEST_LOG_NAME, "=== ingestion ")
                if outcome == "failed"
                else None,
                "finishedUtc": _utc_now(),
            }
            if self._stop_file is not None:
                try:
                    self._stop_file.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("ingest_stop_file_kept type=%s", type(exc).__name__)
            self._process = self._batch = self._stop_file = None
            self._stopping = False
            _clear_ingest_job()
            logger.info("ingest_exited batch=%s code=%s outcome=%s", batch, code, outcome)
            if outcome == "completed" and _shutdown_requested(self._folder(batch)):
                _shut_down_windows()


# The merged PDF of a scanned folder goes into the folder of INGEST_MERGED_PDF_DIR, named after the book;
# an existing PDF is never overwritten: the next free "Name (2).pdf" is taken (decision M4). The ingestion
# cannot write there itself (the low integrity label of the project folder, as for the shutdown below), so
# this agent copies every published source's merged.pdf when the process has ended. A copy that fails
# leaves the file and a warning, and is tried again at the next end.
MERGED_DIR_VARIABLE = "INGEST_MERGED_PDF_DIR"
_STATE_WRITE_ATTEMPTS = 40


def merged_pdf_dir(repo_dir: Path) -> str:
    """INGEST_MERGED_PDF_DIR as the ingestion reads it: the environment first, then the project's .env."""
    value = os.environ.get(MERGED_DIR_VARIABLE)
    if value is None:
        try:
            lines = (repo_dir / ".env").read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            lines = []
        for line in lines:
            key, separator, rest = line.strip().removeprefix("export ").partition("=")
            if separator and key.strip() == MERGED_DIR_VARIABLE:
                value = _dotenv_value(rest)
    return (value or "").strip()


# A value as python-dotenv reads it: quoted, or up to a comment that follows a space.
def _dotenv_value(raw: str) -> str:
    raw = raw.strip()
    if raw[:1] in ("'", '"') and raw[0] in raw[1:]:
        return raw[1 : raw.index(raw[0], 1)]
    return re.split(r"\s+#", raw, maxsplit=1)[0].strip()


def _failure_reason(exc: BaseException, folder: Path) -> str:
    if isinstance(exc, PermissionError):
        return "denied"
    # Windows Defender's Controlled Folder Access answers "not found" for a folder that exists.
    if isinstance(exc, FileNotFoundError) and folder.is_dir():
        return "blocked"
    return "other"


def _copy_without_overwrite(source: Path, folder: Path, name: str, temporary_name: str) -> Path:
    temporary = folder / temporary_name
    try:
        shutil.copyfile(source, temporary)
        number = 1
        while True:
            target = folder / (f"{name} ({number}).pdf" if number > 1 else f"{name}.pdf")
            number += 1
            if target.exists():
                continue
            try:
                # Unlike os.replace, refused on Windows when the name was taken meanwhile.
                os.rename(temporary, target)
            except FileExistsError:
                continue
            return target
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _write_json(path: Path, data: Any) -> None:
    temporary = path.with_name(f".{path.name}.agent.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for attempt in range(_STATE_WRITE_ATTEMPTS):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            # The app reads the file at this moment.
            if attempt + 1 == _STATE_WRITE_ATTEMPTS:
                raise
            time.sleep(0.05)


def save_merged_pdfs(repo_dir: Path, folder: Path) -> None:
    """Copy the merged PDFs the batch in `folder` still holds; the process of the batch has ended."""
    try:
        batch = json.loads((folder / "batch.json").read_text(encoding="utf-8"))
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    configured = merged_pdf_dir(repo_dir)
    changed = False
    for source in batch.get("sources", []):
        index = source.get("index")
        work = state.get("sources", {}).get(str(index))
        merged = folder / str(index) / "merged.pdf"
        if (
            source.get("kind") != "folder"
            or source.get("gone")
            or not isinstance(work, dict)
            or work.get("status") != "published"
            or not merged.is_file()
        ):
            continue
        target_dir = Path(configured)
        try:
            if not configured:
                reason = "unset"
            elif not target_dir.is_dir():
                reason = "missing"
            else:
                saved = _copy_without_overwrite(
                    merged, target_dir, str(source["name"]), f".ingest-{folder.name}-{index}.tmp"
                )
                merged.unlink()
                logger.info("merged_pdf_saved batch=%s index=%s path=%s", folder.name, index, saved)
                work.setdefault("warnings", {})["publish"] = []
                changed = True
                continue
            detail = ""
        except OSError as exc:
            reason, detail = _failure_reason(exc, target_dir), f"{type(exc).__name__}: {exc}"
        logger.error("merged_pdf_not_saved index=%s reason=%s %s", index, reason, detail)
        work.setdefault("warnings", {})["publish"] = [
            {
                "code": "merged_pdf_failed",
                "folder": configured,
                "reason": reason,
                "path": str(merged),
            }
        ]
        changed = True
    if changed:
        try:
            _write_json(folder / "state.json", state)
        except OSError as exc:
            logger.error("merged_pdf_state_not_written type=%s", type(exc).__name__)


# The ingestion asks for the shutdown in its state, when everything is finished and the admin's last two
# minutes to prevent it are over. Its own process cannot do it: the project folder carries a low
# integrity label, which .venv's python.exe inherits, and Windows refuses a shutdown from a low integrity
# process ("Access is denied", 2026-12-15). This agent runs the system Python, at medium integrity.
SHUTDOWN_RECENT_SECONDS = 600.0
SHUTDOWN_GRACE_SECONDS = 30


def _shutdown_requested(folder: Path) -> bool:
    try:
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        done = state.get("shutdownDone")
        return (
            bool(state.get("finished"))
            and isinstance(done, (int, float))
            and 0 <= time.time() - done < SHUTDOWN_RECENT_SECONDS
        )
    except (OSError, ValueError, AttributeError):
        return False


def _request_shutdown(grace: int, message: str) -> int:
    """Ask Windows to power off after `grace` seconds without forcing programs closed: one with
    unsaved work may hold the shutdown instead of losing it. Returns 0 or the Windows error."""
    from ctypes import wintypes

    class Privileges(ctypes.Structure):
        # TOKEN_PRIVILEGES with one entry: a LUID is two 32-bit halves, without a gap before it.
        _fields_ = [
            ("count", wintypes.DWORD),
            ("low", wintypes.DWORD),
            ("high", wintypes.LONG),
            ("attributes", wintypes.DWORD),
        ]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi.InitiateShutdownW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    advapi.InitiateShutdownW.restype = wintypes.DWORD
    token = wintypes.HANDLE()
    wanted = Privileges(1, 0, 0, 2)  # SE_PRIVILEGE_ENABLED
    # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY of this process.
    if not advapi.OpenProcessToken(wintypes.HANDLE(-1), 0x28, ctypes.byref(token)):
        return ctypes.get_last_error()
    if not advapi.LookupPrivilegeValueW(
        None, "SeShutdownPrivilege", ctypes.byref(wanted, Privileges.low.offset)
    ):
        return ctypes.get_last_error()
    ctypes.set_last_error(0)
    advapi.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)
    if ctypes.get_last_error():
        return ctypes.get_last_error()
    # SHUTDOWN_POWEROFF; a planned shutdown for "other" reasons.
    return int(advapi.InitiateShutdownW(None, message, grace, 0x8, 0x80000000))


def _shut_down_windows(message: str = "medicina-naturista: sursele sunt gata") -> None:
    code = _request_shutdown(SHUTDOWN_GRACE_SECONDS, message)
    if code:
        logger.error("computer_shutdown_failed code=%s", code)
    else:
        logger.info("computer_shutdown_requested grace_seconds=%s", SHUTDOWN_GRACE_SECONDS)


def ingest_job_file() -> Path:
    return Path(tempfile.gettempdir()) / INGEST_JOB_NAME


# Best effort: without the file a restarted agent only loses the process from sight.
def _write_ingest_job(pid: int, batch: str, stop_file: Path) -> None:
    job = {"pid": pid, "batch": batch, "stopFile": str(stop_file)}
    try:
        ingest_job_file().write_text(json.dumps(job), encoding="utf-8")
    except OSError as exc:
        logger.warning("ingest_job_file_failed type=%s", type(exc).__name__)


def _read_ingest_job() -> tuple[int, str, Path] | None:
    try:
        job = json.loads(ingest_job_file().read_text(encoding="utf-8"))
        pid, batch, stop_file = int(job["pid"]), str(job["batch"]), Path(str(job["stopFile"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (pid, batch, stop_file) if pid > 0 and _BATCH_ID_RE.fullmatch(batch) else None


def _clear_ingest_job() -> None:
    try:
        ingest_job_file().unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("ingest_job_file_kept type=%s", type(exc).__name__)


# The body of POST /ingest/start: {"batch": "<id>"} and nothing else. The id names a folder, so only
# the app's own form of it passes.
def parse_ingest(body: bytes) -> str:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    batch = data.get("batch") if isinstance(data, dict) and set(data) == {"batch"} else None
    if not isinstance(batch, str) or not _BATCH_ID_RE.fullmatch(batch):
        raise AgentError(400, "BAD_REQUEST")
    return batch


class Corpus:
    """The corpus as it is on disk now: its folders, and the SHA-256 of every Markdown file. The app
    cannot read it fast enough itself: hashing the 755 files took it 7 to 28 s through Docker's
    mount (2026-12-14), and 0.2 s here. An unchanged file (size and time) is not read again."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._known: dict[str, tuple[int, int, str]] = {}

    def read(self) -> dict[str, Any]:
        with self._lock:
            folders: list[str] = []
            known: dict[str, tuple[int, int, str]] = {}
            for language in ("ro", "en"):
                base = self.root / language
                for directory, names, files in os.walk(base):
                    names.sort(key=str.casefold)
                    folder = Path(directory)
                    if language == "ro" and folder != base:
                        folders.append(folder.relative_to(base).as_posix())
                    for name in files:
                        if not name.casefold().endswith(".md"):
                            continue
                        path = folder / name
                        relative = path.relative_to(self.root).as_posix()
                        try:
                            known[relative] = self._digest(path, relative)
                        except OSError as exc:
                            # Moved or locked right now; the next reading finds it.
                            logger.warning("corpus_file_skipped type=%s", type(exc).__name__)
            self._known = known
            return {
                "folders": folders,
                "files": {path: digest for path, (_, _, digest) in known.items()},
            }

    def _digest(self, path: Path, relative: str) -> tuple[int, int, str]:
        stat = path.stat()
        known = self._known.get(relative)
        if known is not None and known[:2] == (stat.st_size, stat.st_mtime_ns):
            return known
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return stat.st_size, stat.st_mtime_ns, digest


# The build's own default (same user, same temp folder), so a build started by hand stops on the
# app's "stop all" too. Resolved on use: a missing temp folder fails one call, not the agent.
def knowledge_stop_file() -> Path:
    return Path(tempfile.gettempdir()) / KNOWLEDGE_STOP_NAME


def knowledge_retry_file() -> Path:
    return Path(tempfile.gettempdir()) / KNOWLEDGE_RETRY_NAME


def knowledge_job_file() -> Path:
    return Path(tempfile.gettempdir()) / KNOWLEDGE_JOB_NAME


# Best effort: without the file a restarted agent only loses the build, as before.
def _write_job_file(pid: int, level: str) -> None:
    try:
        knowledge_job_file().write_text(json.dumps({"pid": pid, "level": level}), encoding="ascii")
    except OSError as exc:
        logger.warning("knowledge_job_file_failed type=%s", type(exc).__name__)


def _read_job_file() -> tuple[int, str] | None:
    try:
        job = json.loads(knowledge_job_file().read_text(encoding="ascii"))
        pid, level = int(job["pid"]), str(job["level"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (pid, level) if pid > 0 and level in KNOWLEDGE_LEVELS else None


def _clear_job_file() -> None:
    try:
        knowledge_job_file().unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("knowledge_job_file_kept type=%s", type(exc).__name__)


# The first line of the stop file (stop, pause or yield), or None without one.
def _stop_reason() -> str | None:
    try:
        lines = knowledge_stop_file().read_text(encoding="ascii").splitlines()
    except (OSError, ValueError):
        return None
    return lines[0].strip() if lines else None


# The first line says why: a build tells a pause for a local report (no message for the admin) from
# the admin's stop.
def _write_stop_file(reason: str = "stop") -> None:
    try:
        knowledge_stop_file().write_text(f"{reason}\n{os.getpid()}\n", encoding="ascii")
    except OSError as exc:
        logger.error("knowledge_stop_file_failed type=%s", type(exc).__name__)
        raise AgentError(500, "KNOWLEDGE_STOP_FAILED") from None


# Tidiness only: a build ignores a stop file that was there when it started, and Windows may refuse
# the delete while another process (the virus scanner) holds the file. A pause lifted before the
# build saw the file, if the delete fails, ends that build and the watch starts it again.
def _clear_stop_file() -> None:
    try:
        knowledge_stop_file().unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("knowledge_stop_file_kept type=%s", type(exc).__name__)


def parse_shutdown(body: bytes) -> bool:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"shutdown"}
        or not isinstance(data["shutdown"], bool)
    ):
        raise AgentError(400, "BAD_REQUEST")
    return data["shutdown"]


# Distinct levels and the formula's job (KNOWLEDGE_LEVELS).
def _valid_levels(levels: Any) -> bool:
    return (
        isinstance(levels, list)
        and all(isinstance(level, str) for level in levels)
        and set(levels) <= KNOWLEDGE_LEVELS
        and len(set(levels)) == len(levels)
    )


# The body of POST /knowledge/start ({"levels", "paused", "confirm_removal", "sizes", "ranking",
# "run", "studies"}): the levels that join the pool, with the sizes of some of them ({"facts": 2000},
# each at least 1), those that check the studies of their hypotheses, and whether the pool is
# switched on ("run", true when missing; it alone may come without levels). Anything else is refused.
def parse_knowledge(
    body: bytes,
) -> tuple[tuple[str, ...], bool, bool, dict[str, int], str, bool, tuple[str, ...]]:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    if not isinstance(data, dict) or set(data) - {
        "levels",
        "paused",
        "confirm_removal",
        "sizes",
        "ranking",
        "run",
        "studies",
    }:
        raise AgentError(400, "BAD_REQUEST")
    levels, paused = data.get("levels", []), data.get("paused", False)
    confirm_removal = data.get("confirm_removal", False)
    run = data.get("run", True)
    ranking = data.get("ranking", RANKINGS[0])
    studies = data.get("studies", [])
    sizes = _parse_sizes(data.get("sizes", {}), levels)
    valid = (
        _valid_levels(levels)
        and isinstance(paused, bool)
        and isinstance(confirm_removal, bool)
        and isinstance(run, bool)
        and ranking in RANKINGS
        and isinstance(studies, list)
        and all(level in STUDY_LEVELS and level in levels for level in studies)
        and (bool(levels) or run)
    )
    if not valid:
        raise AgentError(400, "BAD_REQUEST")
    ordered = tuple(_ordered(levels))
    return ordered, paused, confirm_removal, sizes, ranking, run, tuple(studies)


# The body of POST /knowledge/stop: {} switches the pool off and keeps its levels; {"levels"} takes
# those out of the pool; {"waiting": true} takes out every level that waits.
def parse_knowledge_stop(body: bytes) -> tuple[str, tuple[str, ...] | None]:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    if data == {}:
        return "stop", None
    if isinstance(data, dict) and set(data) == {"waiting"} and data["waiting"] is True:
        return "remove", None
    if (
        isinstance(data, dict)
        and set(data) == {"levels"}
        and data["levels"]
        and _valid_levels(data["levels"])
    ):
        return "remove", tuple(_ordered(data["levels"]))
    raise AgentError(400, "BAD_REQUEST")


# The body of POST /knowledge/order: {"levels"}, the waiting levels in the order the admin gave them.
def parse_knowledge_order(body: bytes) -> tuple[str, ...]:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    if not (
        isinstance(data, dict)
        and set(data) == {"levels"}
        and data["levels"]
        and _valid_levels(data["levels"])
    ):
        raise AgentError(400, "BAD_REQUEST")
    return tuple(data["levels"])


def _parse_sizes(raw: Any, levels: Any) -> dict[str, int]:
    if not isinstance(raw, dict) or not isinstance(levels, list):
        raise AgentError(400, "BAD_REQUEST")
    sizes: dict[str, int] = {}
    for key, size in raw.items():
        if key not in levels:
            raise AgentError(400, "BAD_REQUEST")
        if not isinstance(size, int) or isinstance(size, bool) or size < 1:
            raise AgentError(400, "BAD_REQUEST")
        sizes[key] = size
    return sizes


def _ollama_json(
    path: str,
    payload: dict[str, Any] | None = None,
    timeout: float = OLLAMA_REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        f"{OLLAMA_BASE_URL}{path}", data=data, method="GET" if data is None else "POST"
    )
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


@dataclass(frozen=True)
class OllamaLoad:
    model: str
    # "embed" for an embedding model, "generate" for a chat model; both load without input.
    api: str
    keep_alive: int | str | None
    options: dict[str, Any]
    # Models that must stay loaded: the one a running report uses.
    protect: tuple[str, ...] = ()


_MODEL_NAME_RE = re.compile(r"^[\w.:/-]{1,200}$")


# The body of POST /ollama/load: {"model", "api", "keepAlive"?, "options"?, "protect"?}; anything
# else is refused, so the agent only ever sends Ollama a load it understands.
def parse_load(body: bytes) -> OllamaLoad:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    if not isinstance(data, dict):
        raise AgentError(400, "BAD_REQUEST")
    model, api = data.get("model"), data.get("api")
    keep_alive, options = data.get("keepAlive"), data.get("options") or {}
    protect = data.get("protect") or []
    valid = (
        isinstance(model, str)
        and _MODEL_NAME_RE.match(model) is not None
        and api in {"embed", "generate"}
        and (
            keep_alive is None
            or (isinstance(keep_alive, int) and not isinstance(keep_alive, bool))
            or (isinstance(keep_alive, str) and len(keep_alive) <= 20)
        )
        and isinstance(options, dict)
        and len(options) <= 16
        and all(
            isinstance(key, str) and isinstance(value, (int, float, bool))
            for key, value in options.items()
        )
        and isinstance(protect, list)
        and len(protect) <= 8
        and all(isinstance(item, str) and _MODEL_NAME_RE.match(item) for item in protect)
    )
    if not valid:
        raise AgentError(400, "BAD_REQUEST")
    return OllamaLoad(str(model), str(api), keep_alive, dict(options), tuple(protect))


# The body of POST /ollama/release: {"model"}; anything else is refused.
def parse_release(body: bytes) -> str:
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise AgentError(400, "BAD_REQUEST") from None
    model = data.get("model") if isinstance(data, dict) else None
    if not isinstance(model, str) or _MODEL_NAME_RE.match(model) is None:
        raise AgentError(400, "BAD_REQUEST")
    return model


# A model name as /api/ps may list it: Ollama names a model without a tag `<name>:latest`.
def _names(model: str) -> tuple[str, ...]:
    return (model,) if ":" in model.rsplit("/", 1)[-1] else (model, f"{model}:latest")


# Where each loaded model sits: (holds RAM, holds VRAM).
def _ollama_placements() -> dict[str, tuple[bool, bool]]:
    placements: dict[str, tuple[bool, bool]] = {}
    for item in _ollama_json("/api/ps").get("models") or []:
        size, vram = int(item.get("size") or 0), int(item.get("size_vram") or 0)
        placements[str(item["name"])] = (size > vram, vram > 0)
    return placements


# One model per memory: before a load, the loaded models in the RAM or VRAM it needs leave, except
# `keep`. With `wait` the load waits up to OLLAMA_UNLOAD_SECONDS for that memory; a model still
# there after it, or an Ollama that does not answer, only logs: the load goes on.
def _evict_ollama(keep: set[str], *, ram: bool, vram: bool, wait: bool) -> list[str]:
    try:
        victims = [
            name
            for name, (in_ram, in_vram) in _ollama_placements().items()
            if name not in keep and ((ram and in_ram) or (vram and in_vram))
        ]
        for name in victims:
            _ollama_json("/api/generate", {"model": name, "keep_alive": 0})
        deadline = time.monotonic() + OLLAMA_UNLOAD_SECONDS
        remaining = victims
        while wait and remaining:
            if time.monotonic() >= deadline:
                logger.warning("ollama_evict_timeout models=%s", ",".join(remaining))
                break
            time.sleep(OLLAMA_POLL_SECONDS)
            loaded = _ollama_placements()
            remaining = [name for name in victims if name in loaded]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("ollama_evict_skipped type=%s", type(exc).__name__)
        return []
    if victims:
        logger.info("ollama_evicted models=%s ram=%s vram=%s", ",".join(victims), ram, vram)
    return victims


# The loaded models that hold GPU memory, or all of them with every_model.
def _ollama_models(every_model: bool) -> list[str]:
    models = _ollama_json("/api/ps").get("models") or []
    return [
        str(item["name"]) for item in models if every_model or int(item.get("size_vram") or 0) > 0
    ]


def _handler(
    agent: Agent, knowledge: KnowledgeJobs, corpus: Corpus
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        _received = 0.0

        # Every request is logged when it arrives, before anything is done for it, and again when
        # its reply is written, with the seconds in between.
        def _receive(self) -> None:
            self._received = time.monotonic()
            logger.info("request_received method=%s path=%s", self.command, self.path)

        def _reply(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            logger.info(
                "request_replied method=%s path=%s status=%s seconds=%.3f",
                self.command,
                self.path,
                status,
                time.monotonic() - self._received,
            )

        def _allowed(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if host in ALLOWED_HOSTS:
                return True
            self._reply(403, {"error": "HOST_NOT_ALLOWED"})
            return False

        def _allowed_post(self) -> bool:
            if not self._allowed():
                return False
            if any(self.headers.get(name) for name in BROWSER_HEADERS):
                self._reply(403, {"error": "ORIGIN_FORBIDDEN"})
                return False
            return True

        def do_GET(self) -> None:
            self._receive()
            if not self._allowed():
                return
            actions = {
                "/status": agent.status,
                "/models": agent.models,
                "/llamacpp/status": agent.llamacpp_status,
                "/knowledge": knowledge.status,
                "/ingest": knowledge.ingest.status,
                "/corpus": corpus.read,
            }
            action = actions.get(self.path)
            if action is None:
                return self._reply(404, {"error": "NOT_FOUND"})
            self._dispatch(action)

        def do_POST(self) -> None:
            self._receive()
            if not self._allowed_post():
                return
            actions = {
                "/check": agent.check,
                "/start": agent.start,
                "/stop": agent.stop,
                "/llamacpp/start": agent.start_llamacpp,
                "/llamacpp/stop": agent.stop_llamacpp,
                "/ollama/stop": agent.stop_ollama,
                "/ollama/start": agent.start_ollama,
                "/ollama/unload": agent.unload_ollama,
                "/ollama/unload?all=1": lambda: agent.unload_ollama(every_model=True),
                "/knowledge/pause": knowledge.pause,
                "/knowledge/pause?force=1": lambda: knowledge.pause(force=True),
                "/knowledge/resume": knowledge.resume,
                "/knowledge/retry": knowledge.retry,
                "/ingest/stop": knowledge.ingest.stop,
            }
            with_body = {
                "/ollama/load",
                "/ollama/release",
                "/knowledge/start",
                "/knowledge/stop",
                "/knowledge/order",
                "/knowledge/shutdown",
                "/ingest/start",
            }
            if self.path in with_body:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_BODY_BYTES:
                    return self._reply(400, {"error": "BAD_REQUEST"})
                body = self.rfile.read(length)
                if self.path == "/ollama/release":
                    return self._dispatch(lambda: agent.release_ollama(parse_release(body)))
                if self.path == "/knowledge/start":
                    return self._dispatch(lambda: knowledge.start(*parse_knowledge(body)))
                if self.path == "/ingest/start":
                    return self._dispatch(lambda: knowledge.ingest.start(parse_ingest(body)))
                if self.path == "/knowledge/shutdown":
                    return self._dispatch(lambda: knowledge.set_shutdown(parse_shutdown(body)))
                if self.path == "/knowledge/stop":
                    return self._dispatch(lambda: self._stop_knowledge(body))
                if self.path == "/knowledge/order":
                    return self._dispatch(lambda: knowledge.reorder(parse_knowledge_order(body)))
                return self._dispatch(lambda: agent.load_ollama(parse_load(body)))
            action = actions.get(self.path)
            if action is None:
                return self._reply(404, {"error": "NOT_FOUND"})
            self._dispatch(action)

        def _stop_knowledge(self, body: bytes) -> dict[str, Any]:
            action, levels = parse_knowledge_stop(body)
            return knowledge.stop() if action == "stop" else knowledge.remove(levels)

        def _dispatch(self, action: Any) -> None:
            logger.info("action_start method=%s path=%s", self.command, self.path)
            try:
                self._reply(200, action())
            except AgentError as exc:
                self._reply(exc.status, {"error": exc.code})
            except OSError as exc:
                logger.error("request_failed path=%s type=%s", self.path, type(exc).__name__)
                self._reply(500, {"error": "AGENT_FAILED"})

        # The operations log what matters; keep the access log out of it.
        def log_message(self, format: str, *args: object) -> None:
            return

    return Handler


def _arguments() -> tuple[AgentConfig, Path, KnowledgeJobs]:
    parser = argparse.ArgumentParser(description=__doc__)
    repo_dir = Path(__file__).resolve().parents[2]
    # The knowledge build runs from this repository with its own interpreter and dependencies;
    # its log sits under the git-ignored logs/ folder.
    parser.add_argument("--repo-dir", type=Path, default=repo_dir)
    parser.add_argument(
        "--knowledge-python", type=Path, default=repo_dir / ".venv" / "Scripts" / "python.exe"
    )
    parser.add_argument(
        "--knowledge-log", type=Path, default=repo_dir / "logs" / "knowledge-build.log"
    )
    # pythonw (the logon task) has no console, so the agent writes its own log.
    parser.add_argument("--agent-log", type=Path, default=Path(r"C:\Colibri\agent.log"))
    parser.add_argument("--colibri-dir", type=Path, default=Path(r"C:\Colibri\colibri-v2.2.0"))
    parser.add_argument(
        "--model",
        type=Path,
        # Imported with the MTP head (`coli import ... --mtp MTP\mtp-...-shared-Q8_0.gguf --out`):
        # the head drafts three tokens a step, and at the same RAM the decode went from 4.9 to
        # 6.8 tok/s with the prompt read as fast (2026-11-26). Without the head: the plain
        # Qwen3.8-Flash-Next-UD-Q2_0.colibri next to it.
        default=Path(
            r"C:\Colibri\Models\Qwen3.8-Flash-Next-GGUF\UD-Q2_0"
            r"\Qwen3.8-Flash-Next-UD-Q2_0-mtp.colibri"
        ),
    )
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--serve-port", type=int, default=8010)
    parser.add_argument("--ctx", type=int, default=32768)
    parser.add_argument("--model-id", default="qwen3.8-flash-next-colibri")
    parser.add_argument("--log-file", type=Path, default=Path(r"C:\Colibri\serve.log"))
    # This laptop's 24 physical cores less one, as Colibri's Qwen3.8 guide runs it (the spare
    # core keeps the gateway and the OS from stalling the engine's threads); 0 keeps Colibri's
    # own default.
    parser.add_argument("--threads", type=int, default=DEFAULT_THREADS)
    parser.add_argument("--cap", type=int, default=DEFAULT_CAP)
    parser.add_argument("--prefix-dir", type=Path, default=Path(r"C:\Colibri\prefix-cache"))
    parser.add_argument("--prefill-rows", type=int, default=DEFAULT_PREFILL_ROWS)
    parser.add_argument(
        "--ollama-dir",
        type=Path,
        default=Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama",
    )
    parser.add_argument("--llamacpp-dir", type=Path, default=AgentConfig.llamacpp_dir)
    parser.add_argument("--llamacpp-model", type=Path, default=AgentConfig.llamacpp_model)
    parser.add_argument("--llamacpp-port", type=int, default=AgentConfig.llamacpp_port)
    parser.add_argument("--llamacpp-log-file", type=Path, default=AgentConfig.llamacpp_log_file)
    args = parser.parse_args()
    if args.cap < 0:
        parser.error("--cap must be 0 (Colibri's planner) or a positive number")
    if args.threads < 0:
        parser.error("--threads must be 0 (Colibri's default) or a positive number")
    if not 0 <= args.prefill_rows <= MAX_PREFILL_ROWS:
        parser.error(f"--prefill-rows must be 0 (Colibri's 32) up to {MAX_PREFILL_ROWS}")
    for name in ("port", "serve_port", "llamacpp_port"):
        if not 1 <= getattr(args, name) <= 65535:
            parser.error(f"--{name.replace('_', '-')} must be a valid TCP port")
    if not (args.colibri_dir / "coli.cmd").is_file():
        parser.error(f"coli.cmd not found in {args.colibri_dir}")
    if not args.model.is_dir():
        parser.error(f"model directory not found: {args.model}")
    config = AgentConfig(
        args.colibri_dir,
        args.model,
        args.port,
        args.serve_port,
        args.ctx,
        args.model_id,
        args.log_file,
        args.threads,
        args.cap,
        args.prefix_dir,
        args.ollama_dir,
        args.prefill_rows,
        args.llamacpp_dir,
        args.llamacpp_model,
        args.llamacpp_port,
        args.llamacpp_log_file,
    )
    knowledge = KnowledgeJobs(args.repo_dir, args.knowledge_python, args.knowledge_log)
    return config, args.agent_log, knowledge


def main() -> None:
    config, agent_log, knowledge = _arguments()
    agent_log.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=agent_log,
        encoding="utf-8",
        level=logging.INFO,
        # The thread pairs a request's lines when several are served at once.
        format="%(asctime)s %(levelname)s %(name)s [%(threadName)s] %(message)s",
    )
    knowledge.adopt()
    knowledge.ingest.adopt()
    corpus = Corpus(knowledge.repo_dir / DOCUMENTS_DIR)
    server = ThreadingHTTPServer(
        (LISTEN_HOST, config.port), _handler(Agent(config), knowledge, corpus)
    )
    logger.info(
        "agent_listening port=%s serve_port=%s model_id=%s threads=%s cap=%s prefill_rows=%s",
        config.port,
        config.serve_port,
        config.model_id,
        config.threads or "default",
        config.cap or "auto",
        config.prefill_rows or "default",
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
