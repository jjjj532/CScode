"""CScode Server Protocol — OpenCode-compatible wire conventions.

Modules here define how CScode speaks the OpenCode HTTP API dialect:
event names, error envelopes and path shapes. They are pure (no FastAPI
dependency) so both REST and WebSocket channels can share them.
"""
