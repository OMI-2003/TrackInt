"""Fast UNVERIFIED alerts from community reports (approved by Omar 17 Nov 2026).

gate.py decides which reports trigger an early, labelled heads-up; followup.py resolves each
alert (CONFIRMED / CANCELLED) after the moderator decides; queue_tools.py lightens the
moderator queue. Design: docs/superpowers/specs/2026-11-17-fast-alerts-design.md.
"""
