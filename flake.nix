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
            numpy scipy soundfile sounddevice noisereduce rapidfuzz
            # Praat's analyses (pitch, harmonicity, CPPS) for mic profiles. Its test suite needs
            # `future`, which this nixpkgs doesn't support on Python 3.13; the import check still runs.
            (parselmouth.overridePythonAttrs (_: { doCheck = false; nativeCheckInputs = [ ]; }))
          ]);
          # Audio only: Booth uses ffmpeg's built-in audio filters and codecs, plus LAME (MP3
          # export) and Opus. Dropping the video, TLS and font libraries keeps the app small.
          ffmpeg = (pkgs.ffmpeg-headless.override {
            withHeadlessDeps = false;    # off by default: every external codec, TLS, fonts, video
            buildFfmpeg = true;
            buildFfprobe = true;
            buildAvcodec = true;
            buildAvfilter = true;
            buildAvformat = true;
            buildAvutil = true;
            buildSwresample = true;
            buildSwscale = true;
            withSafeBitstreamReader = true;
            withMp3lame = true;
            withOpus = true;
            withZlib = true;
          }).overrideAttrs { doCheck = false; };   # its tests assume the video helpers
        in [ py pkgs.whisper-cpp ffmpeg ];
    in {
      devShells = forAll (pkgs: { default = pkgs.mkShell { packages = runtimeFor pkgs; }; });
      # `booth` wrapper runs the in-tree sources (so edits apply without a rebuild).
      packages = forAll (pkgs: { runtime = pkgs.buildEnv { name = "voice-booth-runtime"; paths = runtimeFor pkgs; }; });
    };
}
