class BusinessError(Exception):
    """A business-rule violation raised from the service layer.

    main.py turns it into an HTTP response with `status_code` and `{"detail": detail}`,
    so services never need to import FastAPI.
    """

    def __init__(self, detail: str, status_code: int = 409):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
