"""Cuándo sincronizar: lógica pura, con el reloj inyectado (para probarla sin esperar).

- Poco después de arrancar.
- Cada ``interval`` horas desde la última sincronización correcta.
- Al volver de la suspensión: el bucle del agente hace un *tick* cada 60 s; si
  entre dos ticks el reloj ha saltado mucho más, el PC estaba dormido.
- Si falla, reintenta con espera exponencial (5, 10, 20… min, como mucho el intervalo).
- Si otro proceso está sincronizando, vuelve a probar al cabo de poco.
- Como mucho un aviso de «confirma el acceso» cada 12 h, salvo que lo pida el usuario.
"""

from dataclasses import dataclass

from ..service import BUSY, ERROR, LOGIN_REQUIRED, OK

HOUR = 3600.0


@dataclass(frozen=True)
class Timing:
    tick: float = 60.0              # segundos entre ticks del bucle
    startup_delay: float = 30.0     # primera sincronización tras arrancar
    wake_jump: float = 120.0        # salto extra del reloj que se considera suspensión
    wake_delay: float = 30.0        # espera tras despertar (para que vuelva la red)
    backoff_base: float = 300.0     # primer reintento tras un error
    busy_retry: float = 120.0       # reintento si otro proceso está sincronizando
    login_prompt_every: float = 12 * HOUR


class Scheduler:
    def __init__(self, now: float, interval_hours: float = 3.0, timing: Timing | None = None,
                 last_login_prompt: float | None = None):
        self.t = timing or Timing()
        self.interval = interval_hours * HOUR
        self.next_at = now + self.t.startup_delay
        self.last_tick = now
        self.last_ok: float | None = None
        self.failures = 0
        self.last_login_prompt = last_login_prompt
        self.login_needed = False

    def set_interval(self, hours: float, now: float) -> None:
        """Cambia el intervalo; si con el nuevo ya tocaba, sincroniza pronto."""
        self.interval = hours * HOUR
        if self.last_ok is not None and self.failures == 0 and not self.login_needed:
            self.next_at = max(self.last_ok + self.interval, now)

    def tick(self, now: float) -> tuple[bool, bool]:
        """Llamar en cada vuelta del bucle. Devuelve (toca sincronizar, se ha despertado)."""
        woke = now - self.last_tick > self.t.tick + self.t.wake_jump
        self.last_tick = now
        if woke:
            self.next_at = min(self.next_at, now + self.t.wake_delay)
        return now >= self.next_at, woke

    def request_now(self, now: float) -> None:
        self.next_at = now

    def backoff(self) -> float:
        return min(self.t.backoff_base * 2 ** max(self.failures - 1, 0), self.interval)

    def record(self, status: str, now: float) -> None:
        """Apunta el resultado de una sincronización y decide la siguiente."""
        if status == OK:
            self.failures, self.login_needed, self.last_ok = 0, False, now
            self.next_at = now + self.interval
        elif status == BUSY:
            self.next_at = now + self.t.busy_retry
        elif status == LOGIN_REQUIRED:
            # Sin sesión no tiene sentido insistir: se reintenta al ritmo normal
            # (o en cuanto el usuario confirme el acceso).
            self.login_needed = True
            self.next_at = now + self.interval
        else:  # ERROR u otro
            self.failures += 1
            self.next_at = now + self.backoff()

    def should_prompt_login(self, now: float, user_requested: bool = False) -> bool:
        if user_requested:
            return True
        return self.last_login_prompt is None or now - self.last_login_prompt >= self.t.login_prompt_every

    def prompted(self, now: float) -> None:
        self.last_login_prompt = now


__all__ = ["Scheduler", "Timing", "OK", "ERROR", "BUSY", "LOGIN_REQUIRED"]
