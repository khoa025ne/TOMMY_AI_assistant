from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Protocol, Self

import yaml
from pydantic import Field, model_validator

from tommy.contracts.actions import NavigateAction
from tommy.contracts.common import (
    Identifier,
    Label,
    Provenance,
    Role,
    ScreenId,
    Text,
    VerifiedContext,
    WireModel,
)
from tommy.contracts.turns import (
    GuideCondition,
    GuideEvidence,
    GuideEvidenceKind,
    GuideProgress,
    GuideStep,
)

MAX_COMPLETIONS = 200
MAX_REVISION = 10**12


class GuideModule(WireModel):
    module_id: Identifier
    title: Label
    note: Text
    screens: tuple[ScreenId, ...] = ()
    source_ids: tuple[str, ...] = Field(min_length=1)


class GuideLesson(WireModel):
    step: GuideStep
    requires: tuple[Identifier, ...] = ()
    target_screen: ScreenId | None = None


class GuideCourse(WireModel):
    course_id: Identifier
    version: Identifier
    role: Role
    title: Label
    provenance: Provenance
    unavailable_reason: Text | None = None
    modules: tuple[GuideModule, ...] = ()
    lessons: tuple[GuideLesson, ...] = Field(default=(), max_length=MAX_COMPLETIONS)

    @model_validator(mode="after")
    def validate_course(self) -> Self:
        if bool(self.unavailable_reason) == bool(self.lessons):
            raise ValueError("course needs lessons or an unavailability reason")
        if len({module.module_id for module in self.modules}) != len(self.modules):
            raise ValueError("duplicate guide module IDs")
        dependencies = {lesson.step.step_id: lesson.requires for lesson in self.lessons}
        if len(dependencies) != len(self.lessons):
            raise ValueError("duplicate guide step IDs")
        if any(set(requires) - dependencies.keys() for requires in dependencies.values()):
            raise ValueError("unknown guide prerequisite")
        TopologicalSorter(dependencies).prepare()
        for lesson in self.lessons:
            self._validate_step(lesson.step)
        return self

    def _validate_step(self, step: GuideStep) -> None:
        demo = self.provenance is Provenance.DEMO
        if step.target_action is not None:
            raise ValueError("guide action must be resolved from trusted context")
        if not demo and step.precondition is None:
            raise ValueError("verified guide steps require a trusted precondition")
        conditions = (step.completion_criterion, step.precondition)
        if any(
            (condition.kind is GuideEvidenceKind.DEMO_EVENT) != demo
            for condition in conditions
            if condition is not None
        ) or any(source_id.startswith("demo.") != demo for source_id in step.source_ids):
            raise ValueError("guide source and evidence must match course provenance")


class GuideVerifier(Protocol):
    """Check a current precondition or attest a state/readback receipt.

    The server adapter verifies actor, session, entity, course version, predicate,
    and evidence provenance from trusted state independent of the submitted receipt.
    """

    def __call__(
        self,
        context: VerifiedContext,
        course: GuideCourse,
        condition: GuideCondition,
        evidence: GuideEvidence | None,
    ) -> bool: ...


def load_guide_courses(directory: Path) -> tuple[GuideCourse, ...]:
    courses = tuple(
        GuideCourse.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in sorted(directory.glob("*.yaml"))
    )
    if not courses:
        raise ValueError("no guide courses found")
    return courses


class CourseGuide:
    def __init__(
        self,
        courses: Iterable[GuideCourse],
        verifier: GuideVerifier | None = None,
        action_resolver: Callable[[VerifiedContext, ScreenId], NavigateAction | None] | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.courses = tuple(courses)
        self._by_id = {(course.course_id, course.provenance): course for course in self.courses}
        if len(self._by_id) != len(self.courses):
            raise ValueError("duplicate guide course IDs for the same provenance")
        self._verifier = verifier
        self._action_resolver = action_resolver
        self._clock = clock

    def course_for(self, context: VerifiedContext, course_id: str) -> GuideCourse | None:
        provenance = Provenance.DEMO if context.actor.demo else Provenance.VERIFIED
        course = self._by_id.get((course_id, provenance))
        if course is not None and course.role is context.actor.role:
            return course
        return None

    def _progress_course(
        self, context: VerifiedContext, progress: GuideProgress
    ) -> GuideCourse | None:
        course = self.course_for(context, progress.course_id)
        if (
            course is None
            or course.unavailable_reason is not None
            or progress.actor_id != context.actor.actor_id
            or progress.provenance is not course.provenance
        ):
            return None
        return course

    def resume(self, context: VerifiedContext, progress: GuideProgress) -> GuideProgress | None:
        course = self._progress_course(context, progress)
        if course is None:
            return None
        if progress.version == course.version:
            return progress
        return GuideProgress(
            actor_id=progress.actor_id,
            course_id=progress.course_id,
            version=course.version,
            provenance=progress.provenance,
            revision=0,
        )

    def select_step(self, context: VerifiedContext, progress: GuideProgress) -> GuideStep | None:
        course = self._progress_course(context, progress)
        if course is None or course.version != progress.version:
            return None
        now = self._clock()
        completed = self._completed(context, course, progress, now)
        for lesson in course.lessons:
            if self._eligible(context, course, lesson, completed):
                action = self._target_action(context, course, lesson.target_screen, now)
                return lesson.step.model_copy(update={"target_action": action})
        return None

    def completed_step_ids(
        self, context: VerifiedContext, progress: GuideProgress
    ) -> tuple[str, ...]:
        """Project only revalidated stored receipts into GuideView."""
        course = self._progress_course(context, progress)
        if course is None or course.version != progress.version:
            return ()
        completed = self._completed(context, course, progress, self._clock())
        return tuple(
            lesson.step.step_id for lesson in course.lessons if lesson.step.step_id in completed
        )

    def apply_evidence(
        self, context: VerifiedContext, progress: GuideProgress, evidence: GuideEvidence
    ) -> GuideProgress:
        course = self._progress_course(context, progress)
        if (
            course is None
            or course.version != progress.version
            or evidence.scope != context.scope
            or len(progress.completed) >= MAX_COMPLETIONS
            or progress.revision >= MAX_REVISION
            or any(item.evidence_id == evidence.evidence_id for item in progress.completed)
        ):
            return progress
        lesson = next((item for item in course.lessons if item.step.step_id == evidence.step_id), None)
        if lesson is None:
            return progress
        now = self._clock()
        completed = self._completed(context, course, progress, now)
        if not self._eligible(context, course, lesson, completed) or not self._attested(
            context, course, lesson, evidence, now
        ):
            return progress
        return progress.model_copy(
            update={"revision": progress.revision + 1, "completed": (*progress.completed, evidence)}
        )

    def _completed(
        self, context: VerifiedContext, course: GuideCourse, progress: GuideProgress, now: datetime
    ) -> set[str]:
        lessons = {lesson.step.step_id: lesson for lesson in course.lessons}
        completed: set[str] = set()
        seen: set[str] = set()
        for evidence in progress.completed:
            lesson = lessons.get(evidence.step_id)
            if (
                lesson is not None
                and evidence.evidence_id not in seen
                and evidence.scope == context.scope
                and completed.issuperset(lesson.requires)
                and self._attested(context, course, lesson, evidence, now)
            ):
                completed.add(evidence.step_id)
                seen.add(evidence.evidence_id)
        return completed

    def _eligible(
        self, context: VerifiedContext, course: GuideCourse, lesson: GuideLesson, completed: set[str]
    ) -> bool:
        condition = lesson.step.precondition
        return (
            lesson.step.step_id not in completed
            and completed.issuperset(lesson.requires)
            and (condition is None or self._check(context, course, condition, None))
        )

    def _attested(
        self,
        context: VerifiedContext,
        course: GuideCourse,
        lesson: GuideLesson,
        evidence: GuideEvidence,
        now: datetime,
    ) -> bool:
        criterion = lesson.step.completion_criterion
        return (
            evidence.kind is criterion.kind
            and bool(evidence.source_ids)
            and evidence.observed_at <= now
            and set(lesson.step.source_ids).issuperset(evidence.source_ids)
            and self._check(context, course, criterion, evidence)
        )

    def _check(
        self,
        context: VerifiedContext,
        course: GuideCourse,
        condition: GuideCondition,
        evidence: GuideEvidence | None,
    ) -> bool:
        return self._verifier is not None and self._verifier(context, course, condition, evidence) is True

    def _target_action(
        self,
        context: VerifiedContext,
        course: GuideCourse,
        screen: ScreenId | None,
        now: datetime,
    ) -> NavigateAction | None:
        if screen is None or self._action_resolver is None:
            return None
        action = self._action_resolver(context, screen)
        if (
            action is not None
            and action.scope == context.scope
            and action.provenance is course.provenance
            and action.data.screen_id is screen
            and action.expires_at > now
        ):
            return action
        return None
