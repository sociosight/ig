"""Shared IG media constraints; provider HTTP mechanics do not belong here."""
IMAGE_ASPECT_RATIOS = ("2:3", "4:5", "1:1", "16:9")
# Request-wide safety ceiling. Each model declares its own input limit.
MAX_IMAGE_REFERENCES = 16
EXPLICIT_SELECTION_LEVELS = ("hard",)
