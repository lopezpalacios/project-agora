{
  description = "Project Agora - institutional tokenised deposit proof of concept";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs }:
    let
      systems = [ "aarch64-darwin" "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system:
        f (import nixpkgs { inherit system; }));
      pythonEnv = pkgs:
        pkgs.python312.withPackages (ps: with ps; [
          cryptography
          fastapi
          httpx
          lxml
          pydantic
          pytest
          pyyaml
          ruff
          uvicorn
        ]);
      devTools = pkgs: [
        (pythonEnv pkgs)
        pkgs.nodejs_24
        pkgs.git
        pkgs.jq
        pkgs.kind
        pkgs.kubectl
        pkgs.kubernetes-helm
        pkgs.terraform
        pkgs.ansible
        pkgs.bash
        pkgs.coreutils
        pkgs.gnumake
        pkgs.shellcheck
      ];
    in
    {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = devTools pkgs;
          shellHook = ''
            export AGORA_ROOT="$PWD"
            export PYTHONPATH="$PWD''${PYTHONPATH:+:$PYTHONPATH}"
            echo "Project Agora dev shell"
            echo "  python: $(python --version 2>&1)"
            echo "  node:   $(node --version)"
            echo "  tests:  ./scripts/test/all.sh"
          '';
        };
      });

      checks = forAllSystems (pkgs:
        let
          python = pythonEnv pkgs;
        in
        {
          python-tests = pkgs.runCommand "project-agora-python-tests" {
            nativeBuildInputs = [ python pkgs.bash pkgs.coreutils ];
            src = self;
          } ''
            cp -r $src source
            chmod -R u+w source
            cd source
            export HOME="$(mktemp -d)"
            export PYTHONPATH="$PWD"
            pytest -q
            touch $out
          '';

          shell-syntax = pkgs.runCommand "project-agora-shell-syntax" {
            nativeBuildInputs = [ pkgs.bash pkgs.findutils pkgs.shellcheck ];
            src = self;
          } ''
            cp -r $src source
            chmod -R u+w source
            cd source
            shellcheck scripts/*.sh scripts/*/*.sh
            touch $out
          '';
        });

      formatter = forAllSystems (pkgs: pkgs.nixpkgs-fmt);
    };
}
