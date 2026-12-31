import json
def Field(default=None, default_factory=None, description=""):
    return default_factory() if default_factory else default
class BaseModel:
    def __init__(self, **kw):
        for k, v in kw.items(): setattr(self, k, v)
    @classmethod
    def model_validate_json(cls, s): return cls(**json.loads(s))
    def model_dump(self): return dict(self.__dict__)
