"""Teaching-assignment scope for academic request links and enrollment summaries."""

from sqlalchemy import func, select

from .persistence.models import Course, CourseSection, Enrollment, TeachingAssignment


def enrollment_counts(session, section_ids):
    return dict(session.execute(select(Enrollment.section_id, func.count())
        .where(Enrollment.section_id.in_(section_ids)).group_by(Enrollment.section_id)).all())


def assigned_course(session, actor, section_ids, *, lock=False):
    if (not isinstance(section_ids, list) or not 1 <= len(section_ids) <= 100
            or any(type(key) is not int or not 1 <= key <= 2147483647 for key in section_ids)
            or len(set(section_ids)) != len(section_ids)):
        raise ValueError("Select one or more distinct course sections.")
    query = select(CourseSection, Course).join(Course, Course.id == CourseSection.course_id).join(
        TeachingAssignment, TeachingAssignment.section_id == CourseSection.id).where(
        CourseSection.id.in_(section_ids), TeachingAssignment.user_id == actor
    ).order_by(CourseSection.id)
    if lock:
        query = query.with_for_update(of=(TeachingAssignment, CourseSection), read=True)
    rows = session.execute(query).unique().all()
    if {section.id for section, _ in rows} != set(section_ids):
        raise PermissionError("Choose sections assigned to your teaching account.")
    if len({(section.course_id, section.academic_period_id) for section, _ in rows}) != 1:
        raise ValueError("Choose sections of one course in the same academic period.")
    counts = enrollment_counts(session, section_ids)
    total = session.scalar(select(func.count(func.distinct(Enrollment.user_id)))
                           .where(Enrollment.section_id.in_(section_ids))) if counts else None
    course = rows[0][1]
    return dict(code=course.code, title=course.title, sectionIds=sorted(section_ids),
        sections=[dict(crn=section.crn, quota=section.quota, enrollment=counts.get(section.id))
                  for section, _ in rows], recordedParticipants=total)
