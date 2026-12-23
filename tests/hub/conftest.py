from hypothesis import settings

# No deadline, since CI machines vary, and no saved examples, so every run is a fresh hunt.
settings.register_profile("flock", deadline=None, database=None)
settings.load_profile("flock")
