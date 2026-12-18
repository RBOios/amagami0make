// Amagami iOS: static Ogg Vorbis TSS wave decoder (stb_vorbis based).
//
// wuvorbis.dll cannot be loaded on iOS (no dynamic plugins), so this
// implements the engine's ITSSModule / ITSSWaveDecoder interfaces directly
// and is registered through TVPRegisterTSSWaveDecoder. The whole Ogg file
// is read into memory through the engine's storage provider (XP3 archives
// included) and decoded with stb_vorbis (public domain, see stb_vorbis.h).
#include <cassert>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#if !defined(_WIN32)
#include <alloca.h>
#endif

#include "tjsCommHead.h"
#include "PluginImpl.h"
#include "AmagamiVorbisDecoder.h"

#define STB_VORBIS_NO_STDIO
#define FAUDIOAPI
#include "stb_vorbis.h"

namespace {

//---------------------------------------------------------------------------
// ITSSWaveDecoder: one opened Ogg Vorbis stream, 16-bit interleaved PCM out.
//---------------------------------------------------------------------------
class AmagamiVorbisWaveDecoder : public ITSSWaveDecoder
{
	ULONG RefCount;
	std::vector<unsigned char> Data; // must outlive stb_vorbis (open_memory)
	stb_vorbis *Vorbis;
	TSSWaveFormat Format;

public:
	AmagamiVorbisWaveDecoder() : RefCount(1), Vorbis(NULL)
	{
		memset(&Format, 0, sizeof(Format));
	}

	~AmagamiVorbisWaveDecoder()
	{
		if(Vorbis) stb_vorbis_close(Vorbis);
	}

	bool Open(IStream *stream)
	{
		STATSTG stat;
		memset(&stat, 0, sizeof(stat));
		if(FAILED(stream->Stat(&stat, 1 /*STATFLAG_NONAME*/))) return false;
		if(stat.cbSize.QuadPart == 0 || stat.cbSize.QuadPart > 0x7fffffff)
			return false;
		Data.resize((size_t)stat.cbSize.QuadPart);
		size_t done = 0;
		while(done < Data.size())
		{
			ULONG read = 0;
			HRESULT hr = stream->Read(&Data[done],
				(ULONG)(Data.size() - done), &read);
			if(FAILED(hr) || read == 0) return false;
			done += read;
		}

		int error = 0;
		Vorbis = stb_vorbis_open_memory(&Data[0], (int)Data.size(),
			&error, NULL);
		if(!Vorbis) return false;

		stb_vorbis_info info = stb_vorbis_get_info(Vorbis);
		Format.dwSamplesPerSec = (TSS_ULONG)info.sample_rate;
		Format.dwChannels = (TSS_ULONG)info.channels;
		Format.dwBitsPerSample = 16;
		Format.dwSeekable = 1;
		Format.ui64TotalSamples = stb_vorbis_stream_length_in_samples(Vorbis);
		Format.dwTotalTime = info.sample_rate
			? (TSS_ULONG)(Format.ui64TotalSamples * 1000 / info.sample_rate)
			: 0;
		return Format.dwChannels > 0 && Format.dwSamplesPerSec > 0;
	}

	// IUnknown
	HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void **ppv)
	{
		if(!ppv) return E_INVALIDARG;
		*ppv = NULL;
		if(!memcmp(&iid, &IID_IUnknown, 16))
			*ppv = (IUnknown*)this;
		else if(!memcmp(&iid, &IID_ITSSWaveDecoder, 16))
			*ppv = (ITSSWaveDecoder*)this;
		if(*ppv)
		{
			AddRef();
			return S_OK;
		}
		return E_NOINTERFACE;
	}

	ULONG STDMETHODCALLTYPE AddRef() { return ++RefCount; }

	ULONG STDMETHODCALLTYPE Release()
	{
		ULONG r = --RefCount;
		if(r == 0) delete this;
		return r;
	}

	// ITSSWaveDecoder
	HRESULT STDMETHODCALLTYPE GetFormat(TSSWaveFormat *format)
	{
		if(!Vorbis || !format) return E_FAIL;
		*format = Format;
		return S_OK;
	}

	HRESULT STDMETHODCALLTYPE Render(void *buf, TSS_ULONG bufsamplelen,
		TSS_ULONG *rendered, TSS_ULONG *status)
	{
		if(!Vorbis) return E_FAIL;
		int channels = (int)Format.dwChannels;
		TSS_ULONG total = 0;
		while(total < bufsamplelen)
		{
			int want_shorts = (int)((bufsamplelen - total) * channels);
			int got = stb_vorbis_get_samples_short_interleaved(Vorbis,
				channels,
				(short*)buf + total * channels, want_shorts);
			if(got <= 0) break; // end of stream
			total += (TSS_ULONG)got;
		}
		if(rendered) *rendered = total;
		if(status) *status = (total < bufsamplelen) ? 0 : 1;
		return S_OK;
	}

	HRESULT STDMETHODCALLTYPE SetPosition(TSS_UINT64 samplepos)
	{
		if(!Vorbis) return E_FAIL;
		if(samplepos == 0)
			return stb_vorbis_seek_start(Vorbis) ? S_OK : E_FAIL;
		return stb_vorbis_seek(Vorbis, (unsigned int)samplepos)
			? S_OK : E_FAIL;
	}
};

//---------------------------------------------------------------------------
// ITSSModule: advertises ".ogg" and creates decoders via the storage provider.
//---------------------------------------------------------------------------
class AmagamiVorbisModule : public ITSSModule
{
	ULONG RefCount;
	ITSSStorageProvider *StorageProvider;

	static void CopyWide(TSS_LPWSTR dst, const tjs_char *src, TSS_ULONG buflen)
	{
		if(!dst || buflen == 0) return;
		TSS_ULONG i = 0;
		for(; src[i] && i + 1 < buflen; ++i) dst[i] = src[i];
		dst[i] = 0;
	}

public:
	explicit AmagamiVorbisModule(ITSSStorageProvider *provider)
		: RefCount(1), StorageProvider(provider)
	{
		if(StorageProvider) StorageProvider->AddRef();
	}

	~AmagamiVorbisModule()
	{
		if(StorageProvider) StorageProvider->Release();
	}

	// IUnknown
	HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void **ppv)
	{
		if(!ppv) return E_INVALIDARG;
		*ppv = NULL;
		if(!memcmp(&iid, &IID_IUnknown, 16))
			*ppv = (IUnknown*)this;
		else if(!memcmp(&iid, &IID_ITSSModule, 16))
			*ppv = (ITSSModule*)this;
		if(*ppv)
		{
			AddRef();
			return S_OK;
		}
		return E_NOINTERFACE;
	}

	ULONG STDMETHODCALLTYPE AddRef() { return ++RefCount; }

	ULONG STDMETHODCALLTYPE Release()
	{
		ULONG r = --RefCount;
		if(r == 0) delete this;
		return r;
	}

	// ITSSModule
	HRESULT STDMETHODCALLTYPE GetModuleCopyright(TSS_LPWSTR buffer,
		TSS_ULONG buflen)
	{
		CopyWide(buffer, TJS_W("stb_vorbis (public domain)"), buflen);
		return S_OK;
	}

	HRESULT STDMETHODCALLTYPE GetModuleDescription(TSS_LPWSTR buffer,
		TSS_ULONG buflen)
	{
		CopyWide(buffer, TJS_W("Ogg Vorbis (*.ogg) decoder"), buflen);
		return S_OK;
	}

	HRESULT STDMETHODCALLTYPE GetSupportExts(TSS_ULONG index,
		TSS_LPWSTR mediashortname, TSS_LPWSTR buf, TSS_ULONG buflen)
	{
		if(index >= 1) return S_FALSE;
		CopyWide(mediashortname, TJS_W("Ogg Stream Format"), 32);
		CopyWide(buf, TJS_W(".ogg"), buflen);
		return S_OK;
	}

	HRESULT STDMETHODCALLTYPE GetMediaInfo(TSS_LPWSTR,
		ITSSMediaBaseInfo **)
	{
		return E_NOTIMPL;
	}

	HRESULT STDMETHODCALLTYPE GetMediaSupport(TSS_LPWSTR)
	{
		return E_NOTIMPL;
	}

	HRESULT STDMETHODCALLTYPE GetMediaInstance(TSS_LPWSTR url,
		IUnknown **instance)
	{
		if(!instance) return E_INVALIDARG;
		*instance = NULL;
		if(!StorageProvider) return E_FAIL;

		IUnknown *unknown = NULL;
		HRESULT hr = StorageProvider->GetStreamForRead(url, &unknown);
		if(FAILED(hr) || !unknown) return FAILED(hr) ? hr : E_FAIL;

		IStream *stream = NULL;
		hr = unknown->QueryInterface(IID_IStream, (void**)&stream);
		unknown->Release();
		if(FAILED(hr) || !stream) return FAILED(hr) ? hr : E_FAIL;

		AmagamiVorbisWaveDecoder *decoder = new AmagamiVorbisWaveDecoder();
		bool ok = decoder->Open(stream);
		stream->Release();
		if(!ok)
		{
			decoder->Release();
			return E_FAIL;
		}
		*instance = (IUnknown*)(ITSSWaveDecoder*)decoder;
		return S_OK;
	}
};

HRESULT STDMETHODCALLTYPE AmagamiGetVorbisModuleInstance(ITSSModule **out,
	ITSSStorageProvider *provider, IStream *, TSS_HWND)
{
	if(!out) return E_INVALIDARG;
	*out = new AmagamiVorbisModule(provider);
	return S_OK;
}

} // namespace

void AmagamiRegisterVorbisDecoder()
{
	TVPRegisterTSSWaveDecoder(&AmagamiGetVorbisModuleInstance);
}
