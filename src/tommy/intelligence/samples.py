from dataclasses import dataclass

from tommy.contracts.common import ActorContext, Mode, Role


@dataclass(frozen=True, slots=True)
class PromptSample:
    id: str
    label: str
    message: str


def samples_for(actor: ActorContext, mode: Mode) -> tuple[PromptSample, ...]:
    if mode == Mode.GUIDE:
        role = "pm" if actor.role == Role.PM else "sup"
        return (
            PromptSample(
                f"sample:{role}-start",
                f"Hướng dẫn vận hành cho sếp {actor.display_name}",
                "Hướng dẫn vận hành dự án",
            ),
            PromptSample(f"sample:{role}-resume", "Tiếp tục hướng dẫn", "Tiếp tục hướng dẫn"),
        )
    role_sample = (
        PromptSample("sample:pm-today", "Hôm nay cần làm gì?", "Hôm nay cần làm gì")
        if actor.role == Role.PM
        else PromptSample(
            "sample:sup-queue", "Các phương án chờ tôi duyệt", "Các phương án chờ tôi duyệt"
        )
    )
    return (
        role_sample,
        PromptSample("sample:progress", "Dự án này tới đâu?", "Dự án này tới đâu"),
        PromptSample("sample:acceptance", "Tại sao chưa nghiệm thu?", "Tại sao chưa nghiệm thu"),
        PromptSample(
            "sample:drone-upload", "Drone đã gửi dữ liệu chưa?", "Drone đã gửi dữ liệu chưa"
        ),
        PromptSample(
            "sample:route-handoff",
            "Tìm đường và soạn bàn giao",
            "Tìm đường tới điểm tập kết và soạn bàn giao",
        ),
    )
