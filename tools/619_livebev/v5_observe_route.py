"""Mount on the existing authenticated 619 HumanoidAgent workbench."""
import os
from uuid import UUID

from fastapi import HTTPException


def install(workbench):
    if not os.environ.get("PRIMITIVE_DESKTOP_TOKEN"):
        raise RuntimeError("Set PRIMITIVE_DESKTOP_TOKEN before creating the workbench")
    console = workbench.state.console
    if console.agent is None or len(console.robots) != 1:
        raise RuntimeError("V5 observe requires the live single-robot workbench")
    robot = console.robots[0]
    tool = "state.unitree.observe"
    console.agent.registry.get(tool)
    claimed = set()

    @workbench.get("/api/v5/observe")
    async def describe():
        return {"tool": tool, "robot_id": robot.id, "single_image_probe": True}

    @workbench.post("/api/v5/observe")
    async def capture(context: dict):
        capture_id = context.get("capture_request_id")
        try:
            UUID(capture_id)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(422, "invalid capture_request_id")
        if context.get("mode") == "single_image_probe":
            if set(context) != {"mode", "robot_id", "capture_request_id"} or context["robot_id"] != robot.id:
                raise HTTPException(422, "invalid single image request")
            context = dict(context, session_id="observe-probe-" + capture_id, command_id=capture_id)
        elif (context.get("robot_id") != robot.id or type(context.get("anchor_id")) is not int
                or not all(isinstance(context.get(k), str) and 0 < len(context[k]) <= 256 for k in
                           ("session_id", "command_id", "request_id", "viewpoint_id", "hypothesis_id", "map_version"))):
            raise HTTPException(422, "invalid observation context")
        if capture_id in claimed:
            raise HTTPException(409, "capture already requested")
        claimed.add(capture_id)
        call = await console.agent.router.invoke(tool, {}, session_id=context["session_id"],
                    task_id=context["command_id"], robot_id=robot.id, robot_type=robot.type,
                    allowed_tools=(tool,))
        await call.available.wait()
        if call.status != "completed":
            raise HTTPException(409, "observe did not complete")
        records = console.memory.history(context["session_id"], limit=None, event_types=("tool_finished",))
        for record in records:
            if record.source == tool and record.call_id == call.id:
                return {"capture_request_id": capture_id, "call_id": call.id, "event": {
                    "source": tool, "event_type": record.event_type, "call_id": call.id,
                    "payload": record.payload}}
        raise HTTPException(409, "observe completion missing from journal")
