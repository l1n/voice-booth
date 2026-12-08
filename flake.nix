{
  description = "voice-booth: script-aware recording, clap/retake resolution, SFX pull and mastering";

  # Same nixpkgs revision as the system flake, so store paths are shared.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/4100e830e085863741bc69b156ec4ccd53ab5be0";

  outputs = { self, nixpkgs }:
    let
      system = "aarch64-darwin";
      pkgs = import nixpkgs { inherit system; };
      py = pkgs.python3.withPackages (ps: with ps; [
        numpy scipy soundfile sounddevice noisereduce rapidfuzz
        # Praat's analyses (pitch, harmonicity, CPPS) for mic profiles. Its test suite needs
        # `future`, which this nixpkgs doesn't support on Python 3.13; the import check still runs.
        (parselmouth.overridePythonAttrs (_: { doCheck = false; nativeCheckInputs = [ ]; }))
      ]);
      runtime = [ py pkgs.whisper-cpp pkgs.ffmpeg-headless ];
    in {
      devShells.${system}.default = pkgs.mkShell { packages = runtime; };
      # `booth` wrapper runs the in-tree sources (so edits apply without a rebuild).
      packages.${system}.runtime = pkgs.buildEnv { name = "voice-booth-runtime"; paths = runtime; };
    };
}
