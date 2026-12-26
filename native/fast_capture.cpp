/*
 * fast_capture.cpp - DXGI Desktop Duplication, averaged to a small grid
 *
 * capture_init(monitor_index, out_width, out_height) -> 0, or a negative error code
 * capture_grab(out_buf, buf_size) -> 1 new frame (BGRA, out_height rows), 0 no change, negative if the capture is lost
 * capture_get_width(), capture_get_height(), capture_get_rotation(), capture_reset(), capture_cleanup()
 *
 * The GPU halves the frame with mipmaps until it is at least twice the grid; only that small
 * picture is read back, and each cell is the average of its pixels. The texture has the
 * orientation of the panel, so the mapping to cells depends on the rotation of the display.
 *
 * Build: build.bat
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <string.h>
#include <vector>

/* ---- globals -------------------------------------------------- */

static ID3D11Device*           g_device      = NULL;
static ID3D11DeviceContext*    g_context     = NULL;
static IDXGIOutputDuplication* g_duplication = NULL;
static ID3D11Texture2D*        g_mips        = NULL;     /* frame and its halved copies */
static ID3D11ShaderResourceView* g_mipsView  = NULL;
static ID3D11Texture2D*        g_staging     = NULL;     /* smallest level of g_mips */

static int  g_outW        = 64;
static int  g_outH        = 32;
static int  g_screenW     = 0;     /* logical desktop size (DesktopCoordinates) */
static int  g_screenH     = 0;
static int  g_texW        = 0;     /* actual texture size (physical panel orientation) */
static int  g_texH        = 0;
static int  g_level       = 0;     /* index of the smallest level */
static int  g_smallW      = 0;     /* its size */
static int  g_smallH      = 0;
static std::vector<int> g_cellX;   /* cell of the pixel (x, y) of that level: g_cellX[x] + g_cellY[y] */
static std::vector<int> g_cellY;
static int  g_monitorIdx  = 0;
static int  g_rotation    = 0;     /* DXGI_MODE_ROTATION value (0=Identity) */
static BOOL g_initialized = FALSE;

#define SAFE_RELEASE(p) do { if (p) { (p)->Release(); (p) = NULL; } } while(0)
#define EXPORT extern "C" __declspec(dllexport)

/* ---- internal: textures and cells for the current screen ------- */

static void release_textures(void)
{
    SAFE_RELEASE(g_mipsView);
    SAFE_RELEASE(g_mips);
    SAFE_RELEASE(g_staging);
}

static void map_pixels_to_cells(void)
{
    BOOL turned = g_rotation == 2 || g_rotation == 4;   /* the x axis of the texture is the y axis of the desktop */
    BOOL flipX  = g_rotation == 3 || g_rotation == 4;
    BOOL flipY  = g_rotation == 2 || g_rotation == 3;

    g_cellX.resize(g_smallW);
    for (int x = 0; x < g_smallW; x++) {
        int along = flipX ? g_smallW - 1 - x : x;
        g_cellX[x] = turned ? along * g_outH / g_smallW * g_outW : along * g_outW / g_smallW;
    }
    g_cellY.resize(g_smallH);
    for (int y = 0; y < g_smallH; y++) {
        int along = flipY ? g_smallH - 1 - y : y;
        g_cellY[y] = turned ? along * g_outW / g_smallH : along * g_outH / g_smallH * g_outW;
    }
}

static HRESULT ensure_textures(void)
{
    if (g_staging) return S_OK;

    BOOL turned = g_rotation == 2 || g_rotation == 4;
    int minW = 2 * (turned ? g_outH : g_outW);
    int minH = 2 * (turned ? g_outW : g_outH);
    g_level = 0;
    while ((g_texW >> (g_level + 1)) >= minW && (g_texH >> (g_level + 1)) >= minH)
        g_level++;
    g_smallW = g_texW >> g_level;
    g_smallH = g_texH >> g_level;
    map_pixels_to_cells();

    D3D11_TEXTURE2D_DESC desc;
    memset(&desc, 0, sizeof(desc));
    desc.Width            = (UINT)g_texW;
    desc.Height           = (UINT)g_texH;
    desc.MipLevels        = (UINT)g_level + 1;
    desc.ArraySize        = 1;
    desc.Format           = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.Usage            = D3D11_USAGE_DEFAULT;
    desc.BindFlags        = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
    desc.MiscFlags        = D3D11_RESOURCE_MISC_GENERATE_MIPS;
    HRESULT hr = g_device->CreateTexture2D(&desc, NULL, &g_mips);
    if (SUCCEEDED(hr))
        hr = g_device->CreateShaderResourceView(g_mips, NULL, &g_mipsView);

    desc.Width          = (UINT)g_smallW;
    desc.Height         = (UINT)g_smallH;
    desc.MipLevels      = 1;
    desc.Usage          = D3D11_USAGE_STAGING;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    desc.BindFlags      = 0;
    desc.MiscFlags      = 0;
    if (SUCCEEDED(hr))
        hr = g_device->CreateTexture2D(&desc, NULL, &g_staging);
    if (FAILED(hr))
        release_textures();
    return hr;
}

/* ---- internal: average a frame -------------------------------- */

static void copy_small(ID3D11Texture2D* tex)
{
    g_context->CopySubresourceRegion(g_mips, 0, 0, 0, 0, tex, 0, NULL);
    g_context->GenerateMips(g_mipsView);
    g_context->CopySubresourceRegion(g_staging, 0, 0, 0, 0, g_mips, (UINT)g_level, NULL);
}

static HRESULT read_cells(unsigned char* out_buf)
{
    D3D11_MAPPED_SUBRESOURCE mapped;
    HRESULT hr = g_context->Map(g_staging, 0, D3D11_MAP_READ, 0, &mapped);
    if (FAILED(hr)) return hr;

    static std::vector<unsigned> sums;   /* B, G, R and number of pixels per cell */
    sums.assign((size_t)g_outW * g_outH * 4, 0);
    for (int y = 0; y < g_smallH; y++) {
        const unsigned char* sp = (const unsigned char*)mapped.pData + (size_t)y * mapped.RowPitch;
        for (int x = 0; x < g_smallW; x++, sp += 4) {
            unsigned* sum = &sums[(size_t)(g_cellX[x] + g_cellY[y]) * 4];
            sum[0] += sp[0];
            sum[1] += sp[1];
            sum[2] += sp[2];
            sum[3]++;
        }
    }
    g_context->Unmap(g_staging, 0);

    for (size_t i = 0; i < sums.size(); i += 4) {
        unsigned n = sums[i + 3] ? sums[i + 3] : 1;   /* a grid finer than the screen has empty cells */
        for (int c = 0; c < 3; c++)
            out_buf[i + c] = (unsigned char)((sums[i + c] + n / 2) / n);
        out_buf[i + 3] = 255;
    }
    return S_OK;
}

/* ---- internal: acquire duplication ---------------------------- */

static HRESULT acquire_duplication(void)
{
    SAFE_RELEASE(g_duplication);

    IDXGIDevice* dxgiDev = NULL;
    HRESULT hr = g_device->QueryInterface(__uuidof(IDXGIDevice), (void**)&dxgiDev);
    if (FAILED(hr)) return hr;

    IDXGIAdapter* adapter = NULL;
    hr = dxgiDev->GetAdapter(&adapter);
    SAFE_RELEASE(dxgiDev);
    if (FAILED(hr)) return hr;

    IDXGIOutput* output = NULL;
    hr = adapter->EnumOutputs((UINT)g_monitorIdx, &output);
    SAFE_RELEASE(adapter);
    if (FAILED(hr)) return hr;

    DXGI_OUTPUT_DESC odesc;
    output->GetDesc(&odesc);

    /* Logical desktop size (rotation-adjusted coordinates) */
    g_screenW = odesc.DesktopCoordinates.right  - odesc.DesktopCoordinates.left;
    g_screenH = odesc.DesktopCoordinates.bottom - odesc.DesktopCoordinates.top;

    /* Store rotation info */
    g_rotation = (int)odesc.Rotation;
    /* DXGI_MODE_ROTATION:
     *   0 = DXGI_MODE_ROTATION_UNSPECIFIED
     *   1 = DXGI_MODE_ROTATION_IDENTITY    (no rotation)
     *   2 = DXGI_MODE_ROTATION_ROTATE90    (90 degrees clockwise)
     *   3 = DXGI_MODE_ROTATION_ROTATE180
     *   4 = DXGI_MODE_ROTATION_ROTATE270   (90 degrees counter-clockwise)
     */

    /* Determine actual texture size.
     * When rotated, the texture is in physical panel orientation, so W/H are swapped.
     * Example: portrait mode (ROTATE90) - logical 1440x2560, texture 2560x1440
     */
    if (g_rotation == 2 || g_rotation == 4) {
        /* 90 or 270 degree rotation: texture W/H are logical H/W */
        g_texW = g_screenH;
        g_texH = g_screenW;
    } else {
        /* No rotation or 180 degrees: texture matches logical size */
        g_texW = g_screenW;
        g_texH = g_screenH;
    }

    IDXGIOutput1* output1 = NULL;
    hr = output->QueryInterface(__uuidof(IDXGIOutput1), (void**)&output1);
    SAFE_RELEASE(output);
    if (FAILED(hr)) return hr;

    hr = output1->DuplicateOutput(g_device, &g_duplication);
    SAFE_RELEASE(output1);
    return hr;
}

/* ---- capture_init --------------------------------------------- */

EXPORT int capture_init(int monitor_index, int out_width, int out_height)
{
    if (g_initialized) return 0;

    g_monitorIdx = monitor_index;
    g_outW       = out_width;
    g_outH       = out_height;

    /* D3D11 device */
    D3D_FEATURE_LEVEL fl;
    D3D_FEATURE_LEVEL levels[] = { D3D_FEATURE_LEVEL_11_0 };
    HRESULT hr = D3D11CreateDevice(
        NULL,
        D3D_DRIVER_TYPE_HARDWARE,
        NULL,
        0,
        levels,
        1,
        D3D11_SDK_VERSION,
        &g_device,
        &fl,
        &g_context
    );
    if (FAILED(hr)) return -1;

    /* Desktop Duplication */
    hr = acquire_duplication();
    if (FAILED(hr)) return -6;

    hr = ensure_textures();
    if (FAILED(hr)) return -8;

    g_initialized = TRUE;
    return 0;
}

/* ---- capture_grab --------------------------------------------- */

EXPORT int capture_grab(unsigned char* out_buf, int buf_size)
{
    if (!g_initialized) return -1;

    int needed = g_outW * g_outH * 4;
    if (buf_size < needed) return -1;

    DXGI_OUTDUPL_FRAME_INFO fi;
    IDXGIResource* res = NULL;

    HRESULT hr = g_duplication->AcquireNextFrame(0, &fi, &res);
    if (hr == DXGI_ERROR_WAIT_TIMEOUT)
        return 0;   /* no new frame */
    if (FAILED(hr))
        return -2;  /* access lost etc. */

    ID3D11Texture2D* tex = NULL;
    hr = res->QueryInterface(__uuidof(ID3D11Texture2D), (void**)&tex);
    SAFE_RELEASE(res);
    if (FAILED(hr)) {
        g_duplication->ReleaseFrame();
        return -2;
    }

    hr = ensure_textures();
    if (SUCCEEDED(hr))
        copy_small(tex);

    SAFE_RELEASE(tex);
    g_duplication->ReleaseFrame();

    if (FAILED(hr) || FAILED(read_cells(out_buf)))
        return -3;
    return 1;  /* new frame */
}

/* ---- helpers -------------------------------------------------- */

EXPORT int  capture_get_width(void)    { return g_screenW; }
EXPORT int  capture_get_height(void)   { return g_screenH; }
EXPORT int  capture_get_rotation(void) { return g_rotation; }  /* added */

EXPORT void capture_reset(void)
{
    release_textures();
    acquire_duplication();
}

EXPORT void capture_cleanup(void)
{
    release_textures();
    SAFE_RELEASE(g_duplication);
    SAFE_RELEASE(g_context);
    SAFE_RELEASE(g_device);
    g_texW     = 0;
    g_texH     = 0;
    g_rotation = 0;
    g_initialized = FALSE;
}

/* ---- DllMain -------------------------------------------------- */

BOOL WINAPI DllMain(HINSTANCE hDLL, DWORD reason, LPVOID reserved)
{
    (void)hDLL; (void)reserved;
    if (reason == DLL_PROCESS_DETACH)
        capture_cleanup();
    return TRUE;
}
