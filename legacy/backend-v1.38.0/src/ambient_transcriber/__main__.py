from .runtime_env import bootstrap_installed_runtime

bootstrap_installed_runtime()

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
