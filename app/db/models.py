from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    first_name: Mapped[str | None] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255))
    start_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    forbidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settings_version: Mapped[int] = mapped_column(default=0, server_default="0")
    collect_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    quiet_hours_start: Mapped[int | None] = mapped_column(SmallInteger().evaluates_none(), default=22)
    quiet_hours_end: Mapped[int | None] = mapped_column(SmallInteger().evaluates_none(), default=8)

    addresses: Mapped[list[UserAddress]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    zone_subscriptions: Mapped[list[UserZoneSubscription]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserAddress(TimestampMixin, Base):
    __tablename__ = "user_addresses"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(80))
    raw_text: Mapped[str] = mapped_column(Text)
    normalized_text: Mapped[str] = mapped_column(Text)
    district: Mapped[str | None] = mapped_column(String(255), index=True)
    locality: Mapped[str | None] = mapped_column(String(255), index=True)
    street: Mapped[str | None] = mapped_column(String(255), index=True)
    landmark: Mapped[str | None] = mapped_column(String(255), index=True)
    confidence: Mapped[str] = mapped_column(String(20))

    user: Mapped[User] = relationship(back_populates="addresses")


class UserZoneSubscription(TimestampMixin, Base):
    __tablename__ = "user_zone_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mode_version: Mapped[int] = mapped_column(default=0, server_default="0")
    previous_mode: Mapped[str | None] = mapped_column(String(10))
    known_check_id: Mapped[int | None]
    display_name: Mapped[str] = mapped_column(String(255))
    normalized_name: Mapped[str] = mapped_column(String(255), index=True)

    user: Mapped[User] = relationship(back_populates="zone_subscriptions")

    __table_args__ = (UniqueConstraint("user_id", "normalized_name", name="uq_user_zone_subscriptions_term"),)


class Outage(TimestampMixin, Base):
    __tablename__ = "outages"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(80), default="chechenenergo")
    external_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    source_url: Mapped[str] = mapped_column(Text)
    rest_url: Mapped[str | None] = mapped_column(Text)
    event_date: Mapped[date] = mapped_column(Date, index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_text: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    calendar_start: Mapped[date | None] = mapped_column(Date)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pause_reason: Mapped[str | None] = mapped_column(Text)
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_version: Mapped[int] = mapped_column(default=1, server_default="1")

    segments: Mapped[list[OutageSegment]] = relationship(
        back_populates="outage",
        cascade="all, delete-orphan",
    )


class OutageSegment(TimestampMixin, Base):
    __tablename__ = "outage_segments"

    id: Mapped[int] = mapped_column(primary_key=True)
    outage_id: Mapped[int] = mapped_column(ForeignKey("outages.id", ondelete="CASCADE"), index=True)
    event_date: Mapped[date] = mapped_column(Date, index=True)
    starts_at: Mapped[time] = mapped_column(Time)
    ends_at: Mapped[time | None] = mapped_column(Time)
    duration_text: Mapped[str | None] = mapped_column(Text)
    raw_zone: Mapped[str] = mapped_column(Text)
    normalized_zone: Mapped[str] = mapped_column(Text)
    district: Mapped[str | None] = mapped_column(String(255), index=True)
    locality: Mapped[str | None] = mapped_column(String(255), index=True)
    streets: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    landmarks: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    location_data: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    decision: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    segment_hash: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")

    outage: Mapped[Outage] = relationship(back_populates="segments")

    __table_args__ = (
        Index("ix_outage_segments_outage_hash", "outage_id", "segment_hash", unique=True),
        CheckConstraint("(ends_at IS NULL) <> (duration_text IS NULL)", name="ck_segment_end_or_duration"),
    )


class OutageVersion(TimestampMixin, Base):
    __tablename__ = "outage_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    outage_id: Mapped[int] = mapped_column(ForeignKey("outages.id", ondelete="CASCADE"), index=True)
    outage_segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("outage_segments.id", ondelete="CASCADE"),
        index=True,
    )
    version: Mapped[int] = mapped_column()
    content_hash: Mapped[str] = mapped_column(String(64))
    raw_text: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class Notification(TimestampMixin, Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    outage_segment_id: Mapped[int] = mapped_column(
        ForeignKey("outage_segments.id", ondelete="CASCADE"),
        index=True,
    )
    notification_type: Mapped[str] = mapped_column(String(20))
    segment_version: Mapped[int] = mapped_column(default=1, server_default="1")
    address_titles: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    zone_names: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index(
            "uq_notifications_segment_delivery",
            "user_id",
            "outage_segment_id",
            "notification_type",
            "segment_version",
            unique=True,
        ),
    )


class NotificationLog(TimestampMixin, Base):
    __tablename__ = "notification_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    notification_type: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    silent: Mapped[bool] = mapped_column(Boolean)
    parts: Mapped[list[dict]] = mapped_column(JSONB)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_notification_log_history", "user_id", "accepted_at"),
        Index("ix_notification_log_retry", "status", "retry_at"),
    )


class SourceCheck(TimestampMixin, Base):
    __tablename__ = "source_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(80), default="chechenenergo", index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    consecutive_errors: Mapped[int] = mapped_column(default=0, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    poll_details: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    map_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))


class Broadcast(TimestampMixin, Base):
    __tablename__ = "broadcasts"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_telegram_id: Mapped[int] = mapped_column(BigInteger, index=True)
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    sent_count: Mapped[int] = mapped_column(default=0, server_default="0")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    total_users: Mapped[int] = mapped_column(default=0, server_default="0")
    active_users: Mapped[int] = mapped_column(default=0, server_default="0")
    subscribed_users: Mapped[int] = mapped_column(default=0, server_default="0")
    multi_zone_users: Mapped[int] = mapped_column(default=0, server_default="0")
    total_subscriptions: Mapped[int] = mapped_column(default=0, server_default="0")
    channel_subscribers: Mapped[int | None] = mapped_column(nullable=True)


class AdminLog(Base):
    __tablename__ = "admin_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    level: Mapped[str] = mapped_column(String(16), index=True)
    category: Mapped[str] = mapped_column(String(64), default="system", server_default="system", index=True)
    logger_name: Mapped[str] = mapped_column(String(128), default="app", server_default="app")
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
