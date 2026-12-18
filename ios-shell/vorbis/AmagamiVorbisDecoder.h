// Amagami iOS: static Ogg Vorbis TSS wave decoder (stb_vorbis based).
// Replaces wuvorbis.dll, which cannot be loaded as a plugin on iOS.
#ifndef AmagamiVorbisDecoderH
#define AmagamiVorbisDecoderH

// Registers the decoder with the engine (TVPRegisterTSSWaveDecoder).
// Safe to call once during sound system initialization.
void AmagamiRegisterVorbisDecoder();

#endif
