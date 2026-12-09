"""printfarm-slicer: a small service of its own that runs OrcaSlicer (unchanged) on the command line
(docs/features/slicing.md).

A package of its own, a process of its own. The app talks to it over HTTP. No OrcaSlicer code is included here
(licence-slicing.md).
"""
__version__ = "1.0.13"
# What this service does beyond slicing with named profiles, reported in GET /health so the app can say when the
# service is older than it needs (app/domain/slicing.py, SLICER_MIN): "process_from" carries a chosen profile's
# settings over (1.0.11), "adjust" puts print quality and Adjust on top of the profile (1.0.12).
FEATURES = ("process_from", "adjust")
