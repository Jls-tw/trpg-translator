class APIError(Exception): pass
class ClientError(APIError): pass
class ServerError(APIError): pass
