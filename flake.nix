{
  description = "voice-booth: script-aware recording, clap/retake resolution, SFX pull and mastering";

  # Same nixpkgs revision as the system flake, so store paths are shared.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/4100e830e085863741bc69b156ec4ccd53ab5be0";

  outputs = { self, nixpkgs }:
    let
      # Booth.app is macOS-only; the pipeline and terminal recorder also run on Linux.
      systems = [ "aarch64-darwin" "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));
      runtimeFor = pkgs:
        let
          py = pkgs.python3.withPackages (ps: with ps; [
            numpy soundfile sounddevice rapidfuzz
            scipy   # tests only: tests/dsp_test.py checks booth.dsp against it (the app doesn't ship it)
            # Praat's analyses (pitch, harmonicity, CPPS) for mic profiles. Its test suite needs
            # `future`, which this nixpkgs doesn't support on Python 3.13; the import check still runs.
            (parselmouth.overridePythonAttrs (_: { doCheck = false; nativeCheckInputs = [ ]; }))
          ]);
          ffmpeg = pkgs.callPackage ./nix/ffmpeg-audio.nix { };   # audio only (see that file)
          # DTW word timing aborts the whole process on a segment shorter than its median
          # filter (~0.16 s), which a rolling live window hits every few minutes
          whisper = pkgs.whisper-cpp.overrideAttrs (o: {
            patches = (o.patches or [ ]) ++ [ ./nix/whisper-dtw-short-segment.patch ];
          });
        in [ py whisper ffmpeg ];
    in {
      devShells = forAll (pkgs: { default = pkgs.mkShell { packages = runtimeFor pkgs; }; });
      # `booth` wrapper runs the in-tree sources (so edits apply without a rebuild).
      packages = forAll (pkgs: { runtime = pkgs.buildEnv { name = "voice-booth-runtime"; paths = runtimeFor pkgs; }; });
    };
}
