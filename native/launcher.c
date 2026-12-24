/* ToneMatch 4.2.2 / Win32 desktop window with a local WebView2 editor.
   The main window belongs to this EXE. Never mutate another app's windows. */
#define COBJMACROS
#define UNICODE
#define _UNICODE
#include "common.h"
#include <ole2.h>
#include <shlobj.h>
#include <dwmapi.h>
#include <shobjidl.h>
#include <WebView2.h>

#define APPID L"ToneMatch.Desktop.Editor"
#define FAILED_VIEW (WM_APP+7)
static wchar_t root[TM_MAX], host[TM_MAX], sdk[TM_MAX], profile[TM_MAX];
static HWND main_window;
static HINSTANCE instance;
static HANDLE server, pipe_in, job;
static HICON big_icon, small_icon;
static ICoreWebView2Controller *controller;
static ICoreWebView2 *browser;
static wchar_t address[64];
static int closing, fallback, ready;
static ULONGLONG start_time;
static HBRUSH background;

static int fail(const wchar_t *msg) {
    MessageBoxW(NULL,msg,CAPTION,MB_ICONERROR|MB_OK);
    return 1;
}

static int prepend_paths(void) {
    static wchar_t path[TM_MAX],old[TM_MAX];
    static const wchar_t *const dirs[]={L"runtime",L"runtime\\Lib\\site-packages\\onnxruntime\\capi",
        L"runtime\\Lib\\site-packages\\numpy.libs", NULL};
    if(wcschr(root,L';') || GetEnvironmentVariableW(L"PATH",old,TM_MAX)>=TM_MAX)return 0;
    for(int i=0;dirs[i];++i)if(!append(path,root)||!append(path,dirs[i])||!append(path,L";"))return 0;
    return append(path,old)&&SetEnvironmentVariableW(L"PATH",path);
}

/* Use only the private child's stdout to discover its loopback port.
   The token remains in the local HTML, never in a command line or log file. */
static int spawn_server(int desktop,int headless) {
    static wchar_t cmd[TM_MAX];
    STARTUPINFOW si={0};
    PROCESS_INFORMATION pi={0};
    SECURITY_ATTRIBUTES sa={sizeof(sa),NULL,TRUE};
    HANDLE out=NULL,nul=NULL;
    si.cb=sizeof(si);
    cmd[0]=0;
    if(!append(cmd,L"\"")||!append(cmd,host)||!append(cmd,L"\" -B -X utf8 -u \"start.py\"")||
       ((desktop||headless)&&!append(cmd,L" --no-browser"))||(desktop&&!append(cmd,L" --desktop")))return 0;
    if(desktop){
        if(!CreatePipe(&pipe_in,&out,&sa,16384))return 0;
        if(!SetHandleInformation(pipe_in,HANDLE_FLAG_INHERIT,0)){CloseHandle(out);return 0;}
        nul=CreateFileW(L"NUL",GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,
                        OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(nul==INVALID_HANDLE_VALUE){CloseHandle(out);return 0;}
        si.dwFlags=STARTF_USESTDHANDLES;
        si.hStdOutput=out;si.hStdError=nul;si.hStdInput=nul;
    }
    DWORD flags=desktop?CREATE_NO_WINDOW|CREATE_SUSPENDED:(headless?0:CREATE_NEW_CONSOLE);
    BOOL ok=CreateProcessW(host,cmd,NULL,NULL,desktop||headless,flags,NULL,root,&si,&pi);
    if(desktop){CloseHandle(nul);CloseHandle(out);}
    if(!ok)return 0;
    if(desktop){
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limit={0};
        limit.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        job=CreateJobObjectW(NULL,NULL);
        if(job&&(!SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limit,sizeof(limit))||
                 !AssignProcessToJobObject(job,pi.hProcess))){CloseHandle(job);job=NULL;}
        if(ResumeThread(pi.hThread)==(DWORD)-1){
            TerminateProcess(pi.hProcess,1);
            CloseHandle(pi.hThread);CloseHandle(pi.hProcess);return 0;
        }
    }
    CloseHandle(pi.hThread);
    server=pi.hProcess;
    return 1;
}
static void stop_server(void) {
    if(job){CloseHandle(job);job=NULL;}
    if(server){
        if(WaitForSingleObject(server,250)==WAIT_TIMEOUT) TerminateProcess(server,0);
        CloseHandle(server);server=NULL;
    }
    if(pipe_in){CloseHandle(pipe_in);pipe_in=NULL;}
}
static void on_error(void) {
    if(!closing && main_window)PostMessageW(main_window,FAILED_VIEW,0,0);
}
static void fit(void) {
    RECT bounds;
    if(!controller||!GetClientRect(main_window,&bounds))return;
    if(bounds.right>0&&bounds.bottom>0)ICoreWebView2Controller_put_Bounds(controller,bounds);
}
static HICON get_icon(int size) {
    return (HICON)LoadImageW(instance,MAKEINTRESOURCEW(1),IMAGE_ICON,size,size,LR_DEFAULTCOLOR);
}
static void update_icons(HWND w, UINT dpi) {
    HICON sm=get_icon(GetSystemMetricsForDpi(SM_CXSMICON,dpi));
    HICON bg=get_icon(GetSystemMetricsForDpi(SM_CXICON,dpi));
    if(sm){SendMessageW(w,WM_SETICON,ICON_SMALL,(LPARAM)sm);if(small_icon)DestroyIcon(small_icon);small_icon=sm;}
    if(bg){SendMessageW(w,WM_SETICON,ICON_BIG,(LPARAM)bg);if(big_icon)DestroyIcon(big_icon);big_icon=bg;}
}

/* Single-window application. Handlers have static storage and stay alive until exit. */
static const GUID unknown_iid={0,0,0,{0xc0,0,0,0,0,0,0,0x46}};
static int same_iid(REFIID a,REFIID b){
    const BYTE *x=(const BYTE*)a,*y=(const BYTE*)b;
    for(int i=0;i<16;i++)if(x[i]!=y[i])return 0;
    return 1;
}
#define HANDLER(tag,type,callback,...) \
    static const GUID tag##_iid=__VA_ARGS__; \
    static HRESULT STDMETHODCALLTYPE tag##_query(type *self,REFIID requested,void **out){ \
        if(!out)return E_POINTER; *out=NULL; \
        if(!same_iid(requested,&unknown_iid)&&!same_iid(requested,&tag##_iid))return E_NOINTERFACE; \
        *out=self;return S_OK; } \
    static ULONG STDMETHODCALLTYPE tag##_add(type *self){(void)self;return 2;} \
    static ULONG STDMETHODCALLTYPE tag##_drop(type *self){(void)self;return 1;} \
    static type##Vtbl tag##_vt={tag##_query,tag##_add,tag##_drop,callback}; \
    static type tag={&tag##_vt}

static HRESULT STDMETHODCALLTYPE block_popup(ICoreWebView2NewWindowRequestedEventHandler *self,
        ICoreWebView2 *from, ICoreWebView2NewWindowRequestedEventArgs *e) {
    (void)self;(void)from;
    return ICoreWebView2NewWindowRequestedEventArgs_put_Handled(e,TRUE);
}
HANDLER(popup,ICoreWebView2NewWindowRequestedEventHandler,block_popup,
    {0xd4c185fe,0xc81c,0x4989,{0x97,0xaf,0x2d,0x3f,0xa7,0xab,0x56,0x51}});
static HRESULT STDMETHODCALLTYPE local_navigation(ICoreWebView2NavigationStartingEventHandler *self,
        ICoreWebView2 *from, ICoreWebView2NavigationStartingEventArgs *args){
    (void)self;(void)from;
    LPWSTR uri=NULL;
    HRESULT hr=ICoreWebView2NavigationStartingEventArgs_get_Uri(args,&uri);
    int allowed=SUCCEEDED(hr)&&uri&&!lstrcmpW(uri,address);
    /* A download can have an object URL generated by this editor. */
    if(!allowed&&uri&&wcslen(uri)>=5+wcslen(address)&&
       CompareStringOrdinal(uri,5,L"blob:",5,FALSE)==CSTR_EQUAL&&
       CompareStringOrdinal(uri+5,(int)wcslen(address),address,-1,FALSE)==CSTR_EQUAL)allowed=1;
    if(uri)CoTaskMemFree(uri);
    if(!allowed)ICoreWebView2NavigationStartingEventArgs_put_Cancel(args,TRUE);
    return S_OK;
}
HANDLER(nav,ICoreWebView2NavigationStartingEventHandler,local_navigation,
    {0x9adbe429,0xf36d,0x432b,{0x9d,0xdc,0xf8,0x88,0x1f,0xbd,0x76,0xe3}});
static HRESULT STDMETHODCALLTYPE got_controller(ICoreWebView2CreateCoreWebView2ControllerCompletedHandler *self,
        HRESULT result, ICoreWebView2Controller *c) {
    (void)self;
    if(closing)return S_OK;
    if(FAILED(result)||!c){on_error();return S_OK;}
    controller=c;ICoreWebView2Controller_AddRef(c);
    EventRegistrationToken token;
    if(FAILED(ICoreWebView2Controller_get_CoreWebView2(c,&browser))||!browser||
        FAILED(ICoreWebView2_add_NavigationStarting(browser,&nav,&token))||
        FAILED(ICoreWebView2_add_NewWindowRequested(browser,&popup,&token))){on_error();return S_OK;}
    ICoreWebView2Settings *prefs=NULL;
    if(SUCCEEDED(ICoreWebView2_get_Settings(browser,&prefs))&&prefs){
        ICoreWebView2Settings_put_IsStatusBarEnabled(prefs,FALSE);
        ICoreWebView2Settings_Release(prefs);
    }
    fit();
    ICoreWebView2Controller_put_IsVisible(c,!IsIconic(main_window));
    if(FAILED(ICoreWebView2_Navigate(browser,address))){on_error();return S_OK;}
    ICoreWebView2Controller_MoveFocus(c,COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
    ready=1;
    return S_OK;
}
HANDLER(ctrl_done,ICoreWebView2CreateCoreWebView2ControllerCompletedHandler,got_controller,
    {0x6c4819f3,0xc9b7,0x4260,{0x81,0x27,0xc9,0xf5,0xbd,0xe7,0xf6,0x8c}});
static HRESULT STDMETHODCALLTYPE got_env(ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler *self,
        HRESULT result,ICoreWebView2Environment *env) {
    (void)self;
    if(!closing&&(FAILED(result)||!env||
        FAILED(ICoreWebView2Environment_CreateCoreWebView2Controller(env,main_window,&ctrl_done))))on_error();
    return S_OK;
}
HANDLER(env_done,ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler,got_env,
    {0x4e8a3389,0xc9d8,0x4bd2,{0xb6,0xb5,0x12,0x4f,0xee,0x6c,0xc1,0x4d}});

static void open_editor(unsigned port) {
    typedef HRESULT (STDAPICALLTYPE *CreateEnv)(PCWSTR,PCWSTR,ICoreWebView2EnvironmentOptions*,
             ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler*);
    HMODULE lib=LoadLibraryExW(sdk,NULL,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
    CreateEnv create=lib?(CreateEnv)(void*)GetProcAddress(lib,"CreateCoreWebView2EnvironmentWithOptions"):NULL;
    if(!create||FAILED(SHGetFolderPathW(NULL,CSIDL_LOCAL_APPDATA|CSIDL_FLAG_CREATE,NULL,0,profile))||
       !append(profile,L"\\ToneMatch")){on_error();return;}
    CreateDirectoryW(profile,NULL);
    if(!append(profile,L"\\WebView2")){on_error();return;}
    if(!GetEnvironmentVariableW(L"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",NULL,0))
        SetEnvironmentVariableW(L"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",L"--disable-background-networking --disable-sync --disable-extensions");
    wsprintfW(address,L"http://127.0.0.1:%u/",port);
    if(FAILED(create(NULL,profile,NULL,&env_done)))on_error();
}
static void heartbeat(HWND w) {
    static char line[80];
    static int used;
    if(!server||closing)return;
    if(WaitForSingleObject(server,0)==WAIT_OBJECT_0){
        KillTimer(w,1);
        MessageBoxW(w,L"本地引擎已退出。请先双击 Check.cmd 检查运行环境。",CAPTION,MB_ICONERROR);
        DestroyWindow(w);return;
    }
    if(!ready&&GetTickCount64()-start_time>90000){on_error();return;}
    DWORD avail=0,n=0;
    char buffer[1024];
    if(PeekNamedPipe(pipe_in,NULL,0,NULL,&avail,NULL)&&avail&&ReadFile(pipe_in,buffer,sizeof(buffer),&n,NULL)){
        for(DWORD i=0;i<n&&!address[0];i++){
            char ch=buffer[i];
            if(ch=='\r')continue;
            if(ch!='\n'){if(used<79)line[used++]=ch;continue;}
            line[used]=0;used=0;
            if(line[0]=='T'&&line[1]=='M'&&line[2]=='_'&&line[3]=='P'&&line[4]=='O'&&line[5]=='R'&&line[6]=='T'&&line[7]=='='){
                unsigned port=0;int j=8;
                while(line[j]>='0'&&line[j]<='9'&&j<13)port=10*port+(unsigned)(line[j++]-'0');
                if(!line[j]&&port&&port<=65535)open_editor(port);
            }
        }
    }
}

static LRESULT CALLBACK window_proc(HWND w,UINT msg,WPARAM wp,LPARAM lp) {
    switch(msg){
    case WM_CREATE:{
        BOOL dark=TRUE;
        DwmSetWindowAttribute(w,20,&dark,sizeof(dark));
        update_icons(w,GetDpiForWindow(w));return 0;}
    case WM_DPICHANGED:{
        RECT *r=(RECT*)lp;
        update_icons(w,LOWORD(wp));
        SetWindowPos(w,NULL,r->left,r->top,r->right-r->left,r->bottom-r->top,SWP_NOACTIVATE|SWP_NOZORDER);
        fit();return 0;}
    case WM_SETFOCUS:
        if(controller)ICoreWebView2Controller_MoveFocus(controller,COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
        return 0;
    case WM_MOVE:
        if(controller)ICoreWebView2Controller_NotifyParentWindowPositionChanged(controller);
        break;
    case WM_SIZE:
        if(controller)ICoreWebView2Controller_put_IsVisible(controller,wp!=SIZE_MINIMIZED);
        fit();return 0;
    case WM_PAINT:{
        PAINTSTRUCT ps;RECT rc;
        HDC dc=BeginPaint(w,&ps);GetClientRect(w,&rc);
        FillRect(dc,&rc,background);
        if(!ready){
            int size=MulDiv(64,GetDpiForWindow(w),96);
            HICON ico=get_icon(size);
            if(ico){DrawIconEx(dc,(rc.right-size)/2,(rc.bottom-size)/2,ico,size,size,0,NULL,DI_NORMAL);DestroyIcon(ico);}
        }
        EndPaint(w,&ps);return 0;}
    case WM_TIMER:heartbeat(w);return 0;
    case FAILED_VIEW:
        if(!closing){fallback=1;DestroyWindow(w);}return 0;
    case WM_DESTROY:
        closing=1;
        KillTimer(w,1);
        if(controller)ICoreWebView2Controller_Close(controller);
        if(browser){ICoreWebView2_Release(browser);browser=NULL;}
        if(controller){ICoreWebView2Controller_Release(controller);controller=NULL;}
        PostQuitMessage(0);return 0;
    }
    return DefWindowProcW(w,msg,wp,lp);
}
static int backup(int headless){
    if(!spawn_server(0,headless))return fail(L"无法启动本地引擎，请运行 Check.cmd。");
    DWORD code=0;
    if(headless){WaitForSingleObject(server,INFINITE);GetExitCodeProcess(server,&code);}
    CloseHandle(server);return (int)code;
}
static int wmain(int argc,wchar_t **argv){
    int headless=0,external=0;
    for(int i=1;i<argc;i++){
        if(!wcscmp(argv[i],L"--cpu"))SetEnvironmentVariableW(L"TONEMATCH_DEVICE",L"cpu");
        if(!wcscmp(argv[i],L"--no-browser"))headless=1;
        if(!wcscmp(argv[i],L"--browser"))external=1;
    }
    static wchar_t tmp[TM_MAX];
    if(!locate(root)||!tm_verify(root)||!sibling(host,root,L"runtime\\tmhost.exe")){
        if(headless){write_error(TM_CHECK_NOTICE);return 1;}
        return fail(TM_CHECK_NOTICE);
    }
    if(!sibling(tmp,root,L"models\\parts.onnx")||!prepend_paths())
        return fail(L"请将完整软件包解压到不含分号的本地短路径。");
    if(external||headless||!sibling(sdk,root,L"runtime\\WebView2Loader.dll"))return backup(headless);

    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    SetCurrentProcessExplicitAppUserModelID(APPID);
    if(FAILED(OleInitialize(NULL)))return backup(0);
    instance=GetModuleHandleW(NULL);
    background=CreateSolidBrush(RGB(18,19,21));
    WNDCLASSEXW wc={0};
    wc.cbSize=sizeof(wc);wc.hInstance=instance;wc.lpfnWndProc=window_proc;
    wc.hIcon=get_icon(GetSystemMetrics(SM_CXICON));
    wc.hIconSm=get_icon(GetSystemMetrics(SM_CXSMICON));
    wc.hCursor=LoadCursorW(NULL,IDC_ARROW);
    wc.lpszClassName=L"ToneMatch.Desktop.Window";wc.hbrBackground=background;
    if(RegisterClassExW(&wc))
        main_window=CreateWindowExW(WS_EX_APPWINDOW,wc.lpszClassName,CAPTION,
            WS_OVERLAPPEDWINDOW|WS_CLIPCHILDREN,CW_USEDEFAULT,CW_USEDEFAULT,
            CW_USEDEFAULT,CW_USEDEFAULT,NULL,NULL,instance,NULL);
    if(!main_window){OleUninitialize();return backup(0);}
    ShowWindow(main_window,SW_SHOWMAXIMIZED);UpdateWindow(main_window);
    start_time=GetTickCount64();
    if(!spawn_server(1,0)||!SetTimer(main_window,1,100,NULL))on_error();
    MSG msg;
    while(GetMessageW(&msg,NULL,0,0)>0){TranslateMessage(&msg);DispatchMessageW(&msg);}
    stop_server();
    if(big_icon)DestroyIcon(big_icon);
    if(small_icon)DestroyIcon(small_icon);
    UnregisterClassW(wc.lpszClassName,instance);
    if(wc.hIcon)DestroyIcon(wc.hIcon);
    if(wc.hIconSm)DestroyIcon(wc.hIconSm);
    DeleteObject(background);
    OleUninitialize();
    return fallback?backup(0):0;
}
