# ffmpeg with only what an audio app needs: every audio filter, decoders and demuxers for any
# recording or sound effect a user or Freesound hands Booth, encoders and muxers for its exports
# (MP3 via LAME, AAC, Opus, FLAC, WAV), and no video, devices, network or external libraries
# beyond LAME and Opus. About a tenth of ffmpeg-headless.
{ ffmpeg-headless, lib }:
let
  list = kind: names: "--enable-${kind}=${lib.concatStringsSep "," names}";
  decoders = [
    "pcm*" "adpcm*" "dsd*" "flac" "alac" "mp1*" "mp2*" "mp3*" "aac*" "ac3*" "eac3*" "opus" "vorbis"
    "wavpack" "ape" "tta" "tak" "wmav1" "wmav2" "wmapro" "wmalossless" "amrnb" "amrwb" "gsm" "gsm_ms"
    "dca" "truehd" "mlp" "als" "shorten"
  ];
  encoders = [ "pcm*" "flac" "alac" "aac" "libmp3lame" "libopus" ];
  demuxers = [
    "wav" "w64" "flac" "mp3" "mov" "caf" "aiff" "ogg" "matroska" "aac" "loas" "ac3" "eac3" "ape" "wv"
    "tta" "tak" "asf" "amr*" "dts" "truehd" "mlp" "au" "voc" "dsf" "iff" "pcm*" "concat"   # pcm*: raw f32le, s16le...
  ];
  muxers = [ "wav" "w64" "flac" "mp3" "ipod" "mp4" "mov" "ogg" "opus" "null" "pcm*" "caf" "aiff" ];
  parsers = [ "aac*" "ac3" "flac" "mpegaudio" "opus" "vorbis" "dca" "mlp" "gsm" "amr" "tak" ];
  # every filter with no video input or output, as `ffmpeg -filters` classifies them
  filters = builtins.filter (s: s != "") (lib.splitString " " (builtins.replaceStrings [ "\n" ] [ " " ] ''
      aap abench acompressor acontrast acopy acrossfade acrossover acrusher acue adeclick adeclip 
      adecorrelate adelay adenorm aderivative adrc adynamicequalizer adynamicsmooth aecho 
      aemphasis aeval aevalsrc aexciter afade afdelaysrc afftdn afftfilt afir afireqsrc afirsrc 
      aformat afreqshift afwtdn agate aiir aintegral ainterleave alatency alimiter allpass aloop 
      amerge ametadata amix amovie amultiply anequalizer anlmdn anlmf anlms anoisesrc anull 
      anullsink anullsrc apad aperms aphasemeter aphaser aphaseshift apsnr apsyclip apulsator 
      arealtime aresample areverse arls arnndn asdr asegment aselect asendcmd asetnsamples 
      asetpts asetrate asettb ashowinfo asidedata asisdr asoftclip aspectralstats asplit astats 
      astreamselect asubboost asubcut asupercut asuperpass asuperstop atempo atilt atrim 
      axcorrelate bandpass bandreject bass biquad channelmap channelsplit chorus compand 
      compensationdelay concat crossfeed crystalizer dcshift deesser dialoguenhance drmeter 
      dynaudnorm earwax ebur128 equalizer extrastereo firequalizer flanger haas hdcd headphone 
      highpass highshelf hilbert join loudnorm lowpass lowshelf mcompand movie pan replaygain 
      sidechaincompress sidechaingate silencedetect silenceremove sinc sine speechnorm 
      stereotools stereowiden streamselect superequalizer surround tiltshelf treble tremolo 
      vibrato virtualbass volume volumedetect 
  ''));
in
(ffmpeg-headless.override {
  withHeadlessDeps = false;      # off: every external codec, TLS, fonts, video, docs...
  buildFfmpeg = true;            # ...which also turns off the programs and libraries, so back on
  buildFfprobe = true;
  buildAvcodec = true;
  buildAvfilter = true;
  buildAvformat = true;
  buildAvutil = true;
  buildSwresample = true;
  withSafeBitstreamReader = true;
  withMp3lame = true;
  withOpus = true;
  withZlib = true;
}).overrideAttrs (old: {
  configureFlags = old.configureFlags ++ [
    "--disable-decoders" (list "decoder" decoders)
    "--disable-encoders" (list "encoder" encoders)
    "--disable-demuxers" (list "demuxer" demuxers)
    "--disable-muxers" (list "muxer" muxers)
    "--disable-parsers" (list "parser" parsers)
    "--disable-filters" (list "filter" filters)
    "--disable-protocols" (list "protocol" [ "file" "pipe" ])
    "--disable-indevs" "--disable-outdevs" "--disable-hwaccels"
  ];
  doCheck = false;               # its tests assume the parts left out
})
