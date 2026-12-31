class HttpOptions:
    def __init__(self, **k): pass
class Part:
    @staticmethod
    def from_bytes(**k): return k
class ThinkingConfig:
    def __init__(self, **k): self.kw = k
class SafetySetting:
    def __init__(self, category=None, threshold=None): self.category, self.threshold = category, threshold
class GenerateContentConfig:
    def __init__(self, **k): self.kw = k
class UploadFileConfig:
    def __init__(self, **k): pass
