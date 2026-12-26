"""Background asyncio scheduler for due reminders and scheduled workflows."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Dict, Optional

from automation.controller import DeviceController, device_controller
from automation.workflows import WorkflowEngine, workflow_engine
from config.settings import SettingsManager, settings_manager
from security.guard import SecurityGuard, security_guard
from tools.personal import PersonalTools, personal_tools


class JarvisScheduler:
    """Polls due reminders and workflows without busy-waiting."""

    def __init__(
        self,
        personal: PersonalTools = personal_tools,
        workflows: WorkflowEngine = workflow_engine,
        controller: DeviceController = device_controller,
        guard: SecurityGuard = security_guard,
        settings: SettingsManager = settings_manager,
        broadcast: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    ):
        self.personal = personal
        self.workflows = workflows
        self.controller = controller
        self.guard = guard
        self.settings = settings
        self.broadcast = broadcast
        self._task: Optional[asyncio.Task] = None
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def run_tick(self) -> Dict[str, int]:
        if self.guard.is_stopped or not self.settings.get("automation", "scheduler_enabled", True):
            return {"reminders": 0, "workflows": 0}
        rem_count = 0
        wf_count = 0

        for rem in self.personal.pop_due_reminders():
            rem_count += 1
            self.controller.send_notification("JARVIS Reminder", rem["title"])
            if self.broadcast:
                await self.broadcast({
                    "type": "reminder_due",
                    "reminder": rem,
                    "message": f"Reminder due: {rem['title']}",
                })

        for wf in self.workflows.pop_due_workflows():
            wf_count += 1
            res = self.workflows.run_workflow(wf["id"], force_no_approval=False)
            if self.broadcast:
                await self.broadcast({
                    "type": "workflow_scheduled",
                    "workflow": wf["name"],
                    "result": res,
                })

        return {"reminders": rem_count, "workflows": wf_count}

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_tick()
            except Exception:
                pass
            interval = max(5, int(self.settings.get("automation", "scheduler_interval_sec", 15)))
            await asyncio.sleep(interval)
