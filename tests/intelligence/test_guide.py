import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tommy.contracts.actions import NavigateAction, NavigateData
from tommy.contracts.common import ActorContext, Provenance, Role, Scope, ScreenId, VerifiedContext
from tommy.contracts.turns import GuideCondition, GuideEvidence, GuideEvidenceKind, GuideProgress
from tommy.intelligence.guide import CourseGuide, GuideCourse, load_guide_courses

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).with_name("fixtures") / "guide"
OBSERVED_AT = datetime(2026, 12, 16, 9, tzinfo=UTC)
PM_COURSE = "pm-onboarding"
SUP_COURSE = "sup-onboarding"


def context(role: Role = Role.PM, *, demo: bool = True) -> VerifiedContext:
    return VerifiedContext(
        actor=ActorContext(
            actor_id=f"demo-{role.value}",
            display_name="Người dùng mẫu",
            role=role,
            permitted_project_ids=("fixture-project", "another-project"),
            session_id="fixture-session",
            demo=demo,
        ),
        scope=Scope(project_id="fixture-project", conversation_id="fixture-conversation", revision=2),
        verified_at=OBSERVED_AT,
    )


def progress(
    course_id: str, verified: VerifiedContext, *, version: str = "demo-v1"
) -> GuideProgress:
    return GuideProgress(
        actor_id=verified.actor.actor_id,
        course_id=course_id,
        version=version,
        provenance=Provenance.DEMO if verified.actor.demo else Provenance.VERIFIED,
        revision=0,
    )


def receipt(
    verified: VerifiedContext, step: str = "demo-pm-create-project", *, key: str = "created"
) -> GuideEvidence:
    return GuideEvidence(
        evidence_id=key,
        step_id=step,
        kind=GuideEvidenceKind.DEMO_EVENT,
        scope=verified.scope,
        observed_at=OBSERVED_AT,
        source_ids=("demo.guide.pm",),
    )


class FixtureVerifier:
    def __init__(self) -> None:
        self.authorized = False
        self.attested: set[tuple[str, str, str, str, GuideEvidence]] = set()

    def attest(self, verified: VerifiedContext, evidence: GuideEvidence, predicate: str) -> None:
        self.attested.add(
            (verified.actor.actor_id, verified.actor.session_id, "demo-v1", predicate, evidence)
        )

    def __call__(
        self,
        verified: VerifiedContext,
        course: GuideCourse,
        condition: GuideCondition,
        evidence: GuideEvidence | None,
    ) -> bool:
        if evidence is None:
            return condition.predicate_id == "demo.survey.applicable" and self.authorized
        return (
            verified.actor.actor_id,
            verified.actor.session_id,
            course.version,
            condition.predicate_id,
            evidence,
        ) in self.attested


def test_role_courses() -> None:
    courses = load_guide_courses(ROOT / "intelligence" / "workflows")
    pm, sup = courses
    manifest = json.loads((ROOT / "docs/blueprint/source-manifest.json").read_text(encoding="utf-8"))
    source_status = {entry["source_id"]: entry["status"] for entry in manifest["sources"]}
    assert (pm.course_id, sup.course_id) == (PM_COURSE, SUP_COURSE)
    for course in courses:
        actor = context(course.role, demo=False)
        status = progress(course.course_id, actor, version=course.version)
        assert course.unavailable_reason and course.modules and not course.lessons
        production_guide = CourseGuide(courses)
        assert production_guide.course_for(actor, course.course_id) == course
        assert production_guide.select_step(actor, status) is None
        assert not production_guide.completed_step_ids(actor, status)
        for module in course.modules:
            assert all(source_status[source_id] == "CURRENT" for source_id in module.source_ids)

    guide = CourseGuide(load_guide_courses(FIXTURES))
    pm_actor = context(Role.PM)
    sup_actor = context(Role.SUP)
    pm_progress = progress(PM_COURSE, pm_actor)
    pm_step = guide.select_step(pm_actor, pm_progress)
    sup_step = guide.select_step(sup_actor, progress(SUP_COURSE, sup_actor))
    assert pm_step is not None and sup_step is not None
    assert pm_step.source_ids and sup_step.source_ids
    assert pm_step.source_ids == ("demo.guide.pm",)
    assert sup_step.source_ids == ("demo.guide.sup",)
    assert guide.select_step(sup_actor, progress(PM_COURSE, sup_actor)) is None
    assert guide.select_step(context(demo=False), pm_progress) is None
    assert guide.select_step(pm_actor, progress(PM_COURSE, sup_actor)) is None


def test_click_not_completion() -> None:
    verified = context()
    verifier = FixtureVerifier()
    before_click = progress(PM_COURSE, verified)
    evidence = receipt(verified)

    def action_for(context: VerifiedContext, screen: ScreenId) -> NavigateAction:
        return NavigateAction(
            type="NAVIGATE",
            action_id="open-fixture-projects",
            label="Mở dự án mẫu",
            scope=context.scope,
            provenance=Provenance.DEMO,
            expires_at=OBSERVED_AT + timedelta(minutes=1),
            evidence_ids=("demo.navigation.attested",),
            data=NavigateData(screen_id=screen),
        )

    guide = CourseGuide(
        load_guide_courses(FIXTURES), verifier, action_for, clock=lambda: OBSERVED_AT
    )
    step = guide.select_step(verified, before_click)
    assert step is not None and step.target_action is not None
    assert step.target_action.data.screen_id is ScreenId.PROJECTS
    click = evidence.model_copy(update={"evidence_id": step.target_action.action_id})
    after_click = guide.apply_evidence(verified, before_click, click)
    assert after_click.completed == before_click.completed

    verifier.attest(verified, evidence, "demo.project.created")
    after_state = guide.apply_evidence(verified, before_click, evidence)
    assert after_state.completed == (evidence,)
    assert after_state.revision == 1
    assert guide.apply_evidence(verified, after_state, evidence) == after_state
    assert CourseGuide(load_guide_courses(FIXTURES)).apply_evidence(
        verified, before_click, evidence
    ) == before_click


def test_resume_version() -> None:
    verified = context()
    verifier = FixtureVerifier()
    courses = load_guide_courses(FIXTURES)
    guide = CourseGuide(courses, verifier, clock=lambda: OBSERVED_AT)
    evidence = receipt(verified)
    verifier.attest(verified, evidence, "demo.project.created")
    old_progress = guide.apply_evidence(verified, progress(PM_COURSE, verified), evidence)
    assert guide.resume(verified, old_progress) == old_progress
    step = guide.select_step(verified, old_progress)
    assert step is not None and step.step_id == "demo-pm-read-timeline"
    next_version = (courses[0].model_copy(update={"version": "demo-v2"}), courses[1])
    revised_guide = CourseGuide(next_version, verifier, clock=lambda: OBSERVED_AT)
    assert revised_guide.select_step(verified, old_progress) is None
    revised_course = revised_guide.resume(verified, old_progress)
    assert revised_course is not None and revised_course.version == "demo-v2"
    assert revised_course.completed == ()
    assert revised_course.revision == 0
    assert revised_guide.apply_evidence(verified, revised_course, evidence) == revised_course


def test_attestation_cannot_complete_without_sources_or_in_other_revision() -> None:
    verified = context()
    guide = CourseGuide(load_guide_courses(FIXTURES), lambda *_: True, clock=lambda: OBSERVED_AT)
    initial = progress(PM_COURSE, verified)
    forged = receipt(verified).model_copy(update={"source_ids": ()})
    assert guide.apply_evidence(verified, initial, forged) == initial
    stored = guide.apply_evidence(verified, initial, receipt(verified))
    assert stored.revision == 1
    revised = verified.model_copy(update={"scope": verified.scope.model_copy(update={"revision": 3})})
    assert guide.completed_step_ids(revised, stored) == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": GuideEvidenceKind.VERIFIED_STATE},
        {"source_ids": ("web-source.src.app.tsx",)},
        {"scope": Scope(project_id="another-project", conversation_id="fixture-conversation", revision=2)},
        {"scope": Scope(project_id="fixture-project", conversation_id="fixture-conversation", revision=1)},
        {"scope": Scope(project_id="fixture-project", conversation_id="earlier-conversation", revision=2)},
        {"observed_at": OBSERVED_AT + timedelta(seconds=1)},
    ],
)
def test_evidence_must_match_provenance_source_and_current_scope(changes: dict[str, object]) -> None:
    verified = context()
    verifier = FixtureVerifier()
    guide = CourseGuide(load_guide_courses(FIXTURES), verifier, clock=lambda: OBSERVED_AT)
    evidence = receipt(verified).model_copy(update=changes)
    verifier.attest(verified, evidence, "demo.project.created")
    before = progress(PM_COURSE, verified)
    assert guide.apply_evidence(verified, before, evidence) == before


def test_branch_and_parallel_prerequisites() -> None:
    verified = context()
    verifier = FixtureVerifier()
    guide = CourseGuide(load_guide_courses(FIXTURES), verifier, clock=lambda: OBSERVED_AT)
    initial = progress(PM_COURSE, verified)
    created = receipt(verified)
    survey = receipt(verified, "demo-pm-check-survey", key="survey-read")
    timeline = receipt(verified, "demo-pm-read-timeline", key="timeline-read")
    verifier.attest(verified, created, "demo.project.created")
    verifier.attest(verified, survey, "demo.survey.checked")
    verifier.attest(verified, timeline, "demo.timeline.read")

    assert guide.apply_evidence(verified, initial, timeline) == initial
    after_created = guide.apply_evidence(verified, initial, created)
    assert guide.apply_evidence(verified, after_created, survey) == after_created
    verifier.authorized = True
    next_step = guide.select_step(verified, after_created)
    assert next_step is not None and next_step.step_id == survey.step_id
    after_timeline = guide.apply_evidence(verified, after_created, timeline)
    assert after_timeline.completed == (created, timeline)
    assert guide.select_step(verified, after_timeline) == next_step
    assert guide.select_step(verified, guide.apply_evidence(verified, after_timeline, survey)) is None


def test_persisted_evidence_is_rechecked_in_scope() -> None:
    verified = context()
    verifier = FixtureVerifier()
    guide = CourseGuide(load_guide_courses(FIXTURES), verifier, clock=lambda: OBSERVED_AT)
    evidence = receipt(verified)
    stored = progress(PM_COURSE, verified).model_copy(update={"completed": (evidence,)})

    def step_id(verified: VerifiedContext) -> str:
        step = guide.select_step(verified, stored)
        assert step is not None
        return step.step_id

    assert step_id(verified) == evidence.step_id
    verifier.attest(verified, evidence, "demo.project.created")
    assert step_id(verified) == "demo-pm-read-timeline"
    another_project = verified.model_copy(
        update={"scope": verified.scope.model_copy(update={"project_id": "another-project"})}
    )
    assert step_id(another_project) == evidence.step_id
    another_session = verified.model_copy(
        update={"actor": verified.actor.model_copy(update={"session_id": "another-session"})}
    )
    assert guide.apply_evidence(
        another_session, progress(PM_COURSE, verified), evidence
    ) == progress(PM_COURSE, verified)


def test_expired_navigation_cannot_be_emitted() -> None:
    verified = context()

    def resolve_action(verified: VerifiedContext, screen: ScreenId) -> NavigateAction:
        return NavigateAction(
            type="NAVIGATE",
            action_id="expired-fixture-action",
            label="Mở dự án mẫu",
            scope=verified.scope,
            provenance=Provenance.DEMO,
            expires_at=OBSERVED_AT,
            evidence_ids=("demo.navigation.attested",),
            data=NavigateData(screen_id=screen),
        )

    guide = CourseGuide(
        load_guide_courses(FIXTURES), action_resolver=resolve_action, clock=lambda: OBSERVED_AT
    )
    step = guide.select_step(verified, progress(PM_COURSE, verified))
    assert step is not None and step.target_action is None
