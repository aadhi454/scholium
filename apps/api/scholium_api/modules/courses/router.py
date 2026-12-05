"""Course management and cohort membership endpoints."""

from __future__ import annotations

import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from scholium_api.adapters.rate_limit import RateLimiter
from scholium_api.auth.deps import CurrentUser, DbSession, get_course_membership
from scholium_api.db.models import Course, CourseMembership

router = APIRouter(prefix="/v1/courses", tags=["courses"])
_join_limit = RateLimiter(max_requests=15, window_seconds=60, scope="course_join")


class CreateCourseRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=2, max_length=40)
    description: str = Field(default="", max_length=1000)


class JoinCourseRequest(BaseModel):
    invite_code: str = Field(min_length=4, max_length=24)


class CourseResponse(BaseModel):
    id: str
    title: str
    code: str
    description: str
    invite_code: str
    role: str
    created_at: datetime


@router.post("", response_model=CourseResponse, status_code=status.HTTP_201_CREATED)
async def create_course(
    payload: CreateCourseRequest, user: CurrentUser, db: DbSession
) -> CourseResponse:
    if user.default_role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only instructor accounts can create courses.",
        )
    invite = secrets.token_urlsafe(6).upper()[:8]
    course = Course(
        title=payload.title.strip(),
        code=payload.code.strip().upper(),
        description=payload.description.strip(),
        invite_code=invite,
        owner_id=user.id,
    )
    db.add(course)
    await db.flush()
    membership = CourseMembership(course_id=course.id, user_id=user.id, role="instructor")
    db.add(membership)
    await db.commit()
    await db.refresh(course)
    return CourseResponse(
        id=course.id,
        title=course.title,
        code=course.code,
        description=course.description,
        invite_code=course.invite_code,
        role="instructor",
        created_at=course.created_at,
    )


@router.get("", response_model=list[CourseResponse])
async def list_my_courses(user: CurrentUser, db: DbSession) -> list[CourseResponse]:
    stmt = (
        select(Course, CourseMembership.role)
        .join(CourseMembership, CourseMembership.course_id == Course.id)
        .where(CourseMembership.user_id == user.id)
        .order_by(Course.created_at.desc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        CourseResponse(
            id=c.id,
            title=c.title,
            code=c.code,
            description=c.description,
            invite_code=c.invite_code if role in {"instructor", "ta"} else "",
            role=role,
            created_at=c.created_at,
        )
        for c, role in rows
    ]


@router.get("/{course_id}", response_model=CourseResponse)
async def get_course(course_id: str, user: CurrentUser, db: DbSession) -> CourseResponse:
    membership = await get_course_membership(course_id, user, db)
    course = await db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found.")
    return CourseResponse(
        id=course.id,
        title=course.title,
        code=course.code,
        description=course.description,
        invite_code=course.invite_code if membership.role in {"instructor", "ta"} else "",
        role=membership.role,
        created_at=course.created_at,
    )


@router.post("/join", response_model=CourseResponse, dependencies=[Depends(_join_limit)])
async def join_course(
    payload: JoinCourseRequest, user: CurrentUser, db: DbSession
) -> CourseResponse:
    code = payload.invite_code.strip().upper()
    course = await db.scalar(select(Course).where(Course.invite_code == code))
    if course is None:
        raise HTTPException(status_code=404, detail="Invalid course invite code.")

    existing = await db.scalar(
        select(CourseMembership).where(
            CourseMembership.course_id == course.id,
            CourseMembership.user_id == user.id,
        )
    )
    if existing is None:
        existing = CourseMembership(course_id=course.id, user_id=user.id, role="student")
        db.add(existing)
        await db.commit()

    return CourseResponse(
        id=course.id,
        title=course.title,
        code=course.code,
        description=course.description,
        invite_code=course.invite_code if existing.role in {"instructor", "ta"} else "",
        role=existing.role,
        created_at=course.created_at,
    )
