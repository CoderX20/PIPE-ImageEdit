"""Private ONNX worker. Transport carries file paths, never image tensors."""

import json
import sys
from time import monotonic

import numpy as np


def load(request):
    import onnxruntime as ort

    start = monotonic()
    options = ort.SessionOptions()
    options.intra_op_num_threads = request["threads"] or 2
    session = ort.InferenceSession(request["model"], sess_options=options,
                                   providers=["CPUExecutionProvider"])
    inputs, outputs = session.get_inputs(), session.get_outputs()
    if len(inputs) != 1 or len(outputs) != 1:
        raise ValueError("Adapter requires exactly one input and one output")
    inp, out = inputs[0], outputs[0]
    nchw = request["layout"] == "NCHW"
    channel = 1 if nchw else 3
    for node, channels in ((inp, 3), (out, request["channels"])):
        if (node.type != "tensor(float)" or len(node.shape) != 4
                or (isinstance(node.shape[0], int) and node.shape[0] != 1)
                or (isinstance(node.shape[channel], int) and node.shape[channel] != channels)):
            raise ValueError(f"Incompatible float image tensor: {node.name} {node.shape}")
    spatial = (3, 2) if nchw else (2, 1)
    size = [inp.shape[axis] if isinstance(inp.shape[axis], int) else None for axis in spatial]
    for axis in spatial:
        if (isinstance(inp.shape[axis], int) and isinstance(out.shape[axis], int)
                and inp.shape[axis] != out.shape[axis]):
            raise ValueError("Input and output must have matching spatial dimensions")
    return session, inp.name, nchw, request["channels"], {"size": size, "loadElapsedMs": round((monotonic()-start)*1000)}


def main():
    session = None
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            if request["command"] == "load":
                session, name, nchw, channels, result = load(request)
            elif request["command"] == "run" and session is not None:
                data = np.load(request["input"], allow_pickle=False)
                tensor = (data.transpose(2, 0, 1) if nchw else data)[None, ...]
                start = monotonic()
                output = session.run(None, {name: np.ascontiguousarray(tensor)})[0]
                infer_ms = round((monotonic() - start) * 1000)
                expected = (1, channels, *data.shape[:2]) if nchw else (1, *data.shape[:2], channels)
                if output.shape != expected or not np.isfinite(output).all():
                    raise ValueError(f"Unexpected ONNX output tensor: {output.shape}")
                if np.any(output < -0.001) or np.any(output > 1.001):
                    raise ValueError("ONNX output must contain normalized pixels or probabilities")
                result_image = output[0].transpose(1, 2, 0) if nchw else output[0]
                np.save(request["output"], np.clip(result_image, 0, 1), allow_pickle=False)
                result = {"inferenceElapsedMs": infer_ms}
            else:
                raise ValueError("Unexpected ONNX worker command")
            message = {"result": result}
        except Exception as error:
            message = {"error": str(error)}
        sys.stdout.buffer.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
