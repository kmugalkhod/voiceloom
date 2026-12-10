"""Engine Manager: at most one model (TTS or ASR) loaded; unload before switching and after idling."""

from __future__ import annotations

import gc
import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from voiceloom.config import Settings
from voiceloom.engines import registry

log = logging.getLogger("voiceloom.worker")

STATES = ("idle", "downloading", "loading", "generating")


class EngineUnavailable(RuntimeError):
    pass


def default_engine_kwargs(settings: Settings, name: str) -> dict[str, Any]:
    if name == "fake":
        return {"delay_s": settings.fake_delay_s, "fail_on_text": settings.fake_fail_on_text or None}
    return {"settings": settings}


def clear_mlx_cache() -> None:
    """Free MLX's buffer cache, only if mlx was ever imported (never import it here)."""
    mx = sys.modules.get("mlx.core")
    if mx is None:
        return
    for fn in (getattr(mx, "clear_cache", None), getattr(getattr(mx, "metal", None), "clear_cache", None)):
        if callable(fn):
            fn()
            return


def _is_cached(model: Any) -> bool:
    """An engine may expose `is_cached()` (are its pinned weights local?); without it, assume they are."""
    check = getattr(model, "is_cached", None)
    if not callable(check):
        return True
    try:
        return bool(check())
    except Exception:
        log.warning("could not check the model cache", exc_info=True)
        return True


class EngineManager:
    def __init__(
        self,
        settings: Settings,
        *,
        engine_factory: Callable[[str], Any] | None = None,
        transcriber_factory: Callable[[str], Any] | None = None,
        on_state: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._engine_factory = engine_factory or (
            lambda n: registry.create_engine(n, **default_engine_kwargs(settings, n))
        )
        self._transcriber_factory = transcriber_factory or (lambda n: registry.create_transcriber(n))
        self.on_state = on_state
        self.clock = clock
        self._lock = threading.RLock()
        self._model: Any = None
        self._name: str | None = None
        self._kind: str | None = None
        self.state = "idle"
        self.last_used = clock()

    # -- names ------------------------------------------------------------------------------------
    def resolve_tts(self, name: str | None) -> str:
        enabled = self.settings.engine_list
        name = name or self.settings.stock_engine
        if name in enabled:
            return name
        if "fake" in enabled:
            return "fake"  # VOICELOOM_ENGINES=fake runs every job on the fake engine
        raise EngineUnavailable(f"The {name} engine is not enabled (VOICELOOM_ENGINES={self.settings.engines}).")

    def resolve_asr(self) -> str:
        return "fake" if "fake" in self.settings.engine_list else self.settings.asr_engine

    @property
    def loaded_engine(self) -> str | None:
        return self._name if self._model is not None else None

    # -- state ------------------------------------------------------------------------------------
    def set_state(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(state)
        changed = state != self.state
        self.state = state
        if changed and self.on_state:
            self.on_state()

    def touch(self) -> None:
        self.last_used = self.clock()

    # -- loading ----------------------------------------------------------------------------------
    def _switch(self, kind: str, name: str, factory: Callable[[str], Any]) -> Any:
        with self._lock:
            if self._model is not None and self._kind == kind and self._name == name:
                self.touch()
                return self._model
            self.unload()  # never two models in memory
            try:
                model = factory(name)
                cached = _is_cached(model)
                self.set_state("loading" if cached else "downloading")
                log.info("%s %s engine %s", "loading" if cached else "downloading", kind, name)
                model.load()
            except BaseException:
                self.set_state("idle")
                raise
            self._model, self._name, self._kind = model, name, kind
            self.touch()
            self.set_state("idle")
            if self.on_state:
                self.on_state()
            return model

    def tts(self, name: str | None = None) -> Any:
        return self._switch("tts", self.resolve_tts(name), self._engine_factory)

    def transcriber(self) -> Any:
        return self._switch("asr", self.resolve_asr(), self._transcriber_factory)

    def unload(self) -> bool:
        with self._lock:
            if self._model is None:
                return False
            log.info("unloading %s", self._name)
            try:
                self._model.unload()
            finally:
                model = self._model
                self._model, self._name, self._kind = None, None, None
                del model
                gc.collect()
                clear_mlx_cache()
            if self.on_state:
                self.on_state()
            return True

    def maybe_unload_idle(self, now: float | None = None) -> bool:
        """Unload when nothing has used the model for VOICELOOM_IDLE_UNLOAD_S."""
        now = self.clock() if now is None else now
        with self._lock:
            if self._model is None or self.state != "idle":
                return False
            if now - self.last_used < self.settings.idle_unload_s:
                return False
            return self.unload()
