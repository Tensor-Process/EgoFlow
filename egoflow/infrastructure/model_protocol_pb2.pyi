from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor

class HealthRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class HealthReply(_message.Message):
    __slots__ = ("model_id", "model_revision", "model_instance_id", "server_instance_id", "pid", "resident_tensor_bytes", "host_pid")
    MODEL_ID_FIELD_NUMBER: _ClassVar[int]
    MODEL_REVISION_FIELD_NUMBER: _ClassVar[int]
    MODEL_INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    SERVER_INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    PID_FIELD_NUMBER: _ClassVar[int]
    RESIDENT_TENSOR_BYTES_FIELD_NUMBER: _ClassVar[int]
    HOST_PID_FIELD_NUMBER: _ClassVar[int]
    model_id: str
    model_revision: str
    model_instance_id: str
    server_instance_id: str
    pid: int
    resident_tensor_bytes: int
    host_pid: int
    def __init__(self, model_id: _Optional[str] = ..., model_revision: _Optional[str] = ..., model_instance_id: _Optional[str] = ..., server_instance_id: _Optional[str] = ..., pid: _Optional[int] = ..., resident_tensor_bytes: _Optional[int] = ..., host_pid: _Optional[int] = ...) -> None: ...

class InferRequest(_message.Message):
    __slots__ = ("request_id", "model_instance_id", "input_json")
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    MODEL_INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    INPUT_JSON_FIELD_NUMBER: _ClassVar[int]
    request_id: str
    model_instance_id: str
    input_json: str
    def __init__(self, request_id: _Optional[str] = ..., model_instance_id: _Optional[str] = ..., input_json: _Optional[str] = ...) -> None: ...

class InferReply(_message.Message):
    __slots__ = ("request_id", "result_manifest_path")
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    RESULT_MANIFEST_PATH_FIELD_NUMBER: _ClassVar[int]
    request_id: str
    result_manifest_path: str
    def __init__(self, request_id: _Optional[str] = ..., result_manifest_path: _Optional[str] = ...) -> None: ...
