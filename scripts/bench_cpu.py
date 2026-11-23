"""Optional process-local CPU sampling for the Linux benchmark."""

from collections import Counter, defaultdict
from contextvars import ContextVar
from pathlib import Path
from signal import ITIMER_PROF, SIGPROF, setitimer, signal
from types import FrameType

job_context: ContextVar[str | None] = ContextVar("benchmark_job", default=None)
PERIOD_S = 0.01

PHASES = {
    ("worker.py", "_tick"): "plan_admit",
    ("snmp_cache.py", "lease"): "snmp_client",
    ("client.py", "_get_numeric"): "snmp_prepare",
    ("client.py", "_get"): "snmp_prepare",
    ("client.py", "datagram_received"): "dispatch_receive",
    ("runner.py", "interpret"): "transform",
    ("runner.py", "store"): "sql",
    ("impl.py", "_do_get"): "pool_checkout",
    ("session.py", "commit"): "commit",
}


def classify(stack: list[tuple[str, str]]) -> str:
    for path, name in stack:
        if "/codec/ber/" in path:
            return "snmp_ber"
        if "/selector_events.py" in path and name in {"_read_ready", "sendto"}:
            return "dispatch_receive"
        phase = PHASES.get((path.rsplit("/", 1)[-1], name))
        if phase is not None:
            return phase
    return "other"


class CpuSampler:
    def __init__(self) -> None:
        self.previous_handler = None
        self.functions: Counter[str] = Counter()
        self.phases: Counter[str] = Counter()
        self.jobs: dict[str, Counter[str]] = defaultdict(Counter)

    def _sample(self, _signum: int, frame: FrameType | None) -> None:
        stack = []
        while frame is not None:
            code = frame.f_code
            stack.append((code.co_filename, code.co_name))
            frame = frame.f_back
        if not stack:
            return
        path, name = stack[0]
        self.functions[f"{Path(path).name}:{name}"] += 1
        phase = classify(stack)
        self.phases[phase] += 1
        if (job := job_context.get()) is not None:
            self.jobs[job][phase] += 1

    def __enter__(self) -> "CpuSampler":
        self.previous_handler = signal(SIGPROF, self._sample)
        setitimer(ITIMER_PROF, PERIOD_S, PERIOD_S)
        return self

    def __exit__(self, *_exc: object) -> None:
        setitimer(ITIMER_PROF, 0)
        if self.previous_handler is not None:
            signal(SIGPROF, self.previous_handler)
            self.previous_handler = None
