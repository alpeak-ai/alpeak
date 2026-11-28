{
  description = "AI Gym Coach — reproducible dev environment (Python + Node toolchain)";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.05";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
      in
      {
        devShells.default = pkgs.mkShell {
          # Nix pins the *tooling*. We deliberately do NOT put Python here: uv manages a
          # writable CPython (pinned by services/api/.python-version + uv.lock). Basing the
          # venv on the read-only Nix store Python makes `uv sync` fail with EACCES.
          packages = [
            pkgs.uv
            pkgs.nodejs_22
            pkgs.git
          ];

          shellHook = ''
            export UV_PYTHON=3.12               # uv uses CPython 3.12 (fetches/manages if absent)
            export UV_PYTHON_DOWNLOADS=automatic
            export UV_PROJECT_ENVIRONMENT="$PWD/services/api/.venv"  # absolute → never the store
            unset PYTHONPATH                    # don't leak anything into the venv

            if [ -f services/api/uv.lock ]; then
              if ( cd services/api && uv sync --extra llm --extra garmin ); then
                export VIRTUAL_ENV="$UV_PROJECT_ENVIRONMENT"
                export PATH="$VIRTUAL_ENV/bin:$PATH"   # only after a successful sync
              else
                echo "!! uv sync failed — run 'uv sync' in services/api"
              fi
            fi

            if command -v python >/dev/null 2>&1; then PYV=$(python --version 2>&1 | cut -d' ' -f2); else PYV="(run: cd services/api && uv sync)"; fi
            echo "AI Gym Coach dev shell"
            echo "  python $PYV · node $(node --version) · uv $(uv --version | cut -d' ' -f2)"
            echo "  backend → cd services/api && uvicorn app.main:app --reload --port 8080"
            echo "  web     → cd apps/web && npm ci && npm run dev"
          '';
        };
      });
}
