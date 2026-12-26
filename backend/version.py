VERSION_MAJOR = 1
VERSION_MINOR = 14
VERSION_BUILD = 2

def get_version_info():
    return {
        "major": VERSION_MAJOR,
        "minor": VERSION_MINOR,
        "build": VERSION_BUILD,
        "full": f"{VERSION_MAJOR}.{VERSION_MINOR}.{VERSION_BUILD}"
    }
