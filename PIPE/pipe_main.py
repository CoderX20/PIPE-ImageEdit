"""Source-tree entry point and future executable launcher."""

import sys

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "__native_worker":
        from pipe_engine.core.native_worker import main
        raise SystemExit(main(*sys.argv[2:]))
    if sys.argv[1:] == ["__display_worker"]:
        from pipe_engine.core.native_worker import display_main
        display_main()
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "__onnx_worker":
        from pipe_engine.inference.worker import main
        main()
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "__mock_sleep":
        from time import sleep
        sleep(float(sys.argv[2]))
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "__onnx_probe":
        import onnxruntime as ort
        print("CPUExecutionProvider" in ort.get_available_providers())
        raise SystemExit(0)
    if sys.argv[1:] == ["gui"]:
        from pipe_engine.gui import launch
        raise SystemExit(launch())
    from pipe_engine.cli.parser import main
    raise SystemExit(main())
