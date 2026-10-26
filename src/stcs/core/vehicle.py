"""Vehicle behavior is implemented by :class:`TrafficSimulation`.

This module is kept as the public home for vehicle-related helpers as the model
grows. Reproducibility checks belong in the automated test suite, not at import
time; importing this module must not start a simulation or require globals.
"""
