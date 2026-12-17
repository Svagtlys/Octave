"""pi subprocess bridge package (ADR 0004, plan Phase 1).

Owns everything between Octave and `pi --mode rpc` child processes. Plane
discipline mirrors the existing packages: this layer knows the pi protocol,
nothing above it does, and nothing below it knows Octave's domain.
"""
