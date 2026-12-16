"""Bounded readable HTTP response for synthetic source acquisition tests."""
from io import BytesIO


class SourceResponse(BytesIO):
    def __init__(self, *, content, url, headers, raise_for_status=None):
        super().__init__(content)
        self.url = url
        self.headers = headers

    def geturl(self):
        return self.url
