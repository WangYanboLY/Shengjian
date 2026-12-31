//go:build windows

// Windows x64 launcher. The model installer and the reader run without an
// elevated token and use separate, per-user data. No browser extension is needed.
package main

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

//go:embed App/* Runtime.json
var distribution embed.FS

var user = syscall.NewLazyDLL("user32.dll")
var shell = syscall.NewLazyDLL("shell32.dll")
var winReady = regexp.MustCompile("^http://127[.]0[.]0[.]1:[0-9]{1,5}/#[0-9a-f]{64}$")

func ptr(s string) *uint16 { p, _ := syscall.UTF16PtrFromString(s); return p }
func alert(problem string) {
	user.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(ptr(problem))), uintptr(unsafe.Pointer(ptr("声笺 Studio"))), 0x10)
}

type msg struct {
	Window         uintptr
	Message        uint32
	WParam, LParam uintptr
	Time           uint32
	X, Y           int32
	Private        uint32
}

// A modeless, non-blocking notice while the verified runtime is being prepared.
func notice(ready chan<- uintptr) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	width, _, _ := user.NewProc("GetSystemMetrics").Call(0)
	height, _, _ := user.NewProc("GetSystemMetrics").Call(1)
	handle, _, _ := user.NewProc("CreateWindowExW").Call(0,
		uintptr(unsafe.Pointer(ptr("STATIC"))),
		uintptr(unsafe.Pointer(ptr("声笺 Studio　·　正在准备本机运行环境…\r\n首次从 GitHub 下载约 22 MB，请稍候。"))),
		0x90000201, (width-470)/2, (height-84)/2, 470, 84, 0, 0, 0, 0)
	ready <- handle
	if handle == 0 {
		return
	}
	var m msg
	get := user.NewProc("GetMessageW")
	dispatch := user.NewProc("DispatchMessageW")
	for {
		got, _, _ := get.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(got) <= 0 || m.Message == 0x8010 {
			break
		}
		dispatch.Call(uintptr(unsafe.Pointer(&m)))
	}
	user.NewProc("DestroyWindow").Call(handle)
}

func hidden(name string, args ...string) *exec.Cmd {
	cmd := exec.Command(name, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000, HideWindow: true}
	return cmd
}
func exists(p string) bool {
	info, err := os.Stat(p)
	return err == nil && info.Mode().IsRegular()
}

type spec struct{ URL, SHA256, Name, Version string }

func python(root string) (string, error) {
	raw, err := distribution.ReadFile("Runtime.json")
	var all map[string]spec
	if err != nil || json.Unmarshal(raw, &all) != nil || all["windows"].Name == "" {
		return "", errors.New("运行配置损坏。请重新下载声笺。")
	}
	info := all["windows"]
	base := filepath.Join(root, "Core-"+info.Version)
	exe := filepath.Join(base, "python", "python.exe")
	if exists(exe) {
		return exe, nil
	}
	ready := make(chan uintptr)
	go notice(ready)
	if hwnd := <-ready; hwnd != 0 {
		defer user.NewProc("PostMessageW").Call(hwnd, 0x8010, 0, 0)
	}
	staging, err := os.MkdirTemp(root, ".prepare-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(staging)
	tools := filepath.Join(os.Getenv("SystemRoot"), "System32")
	archive := filepath.Join(root, info.Name)
	if !exists(archive) {
		archive = filepath.Join(staging, "python.tar.gz")
		curl := hidden(filepath.Join(tools, "curl.exe"), "--disable", "--proto", "=https", "--proto-redir", "=https", "--fail", "--location", "--silent", "--retry", "3", "--connect-timeout", "24", "--speed-limit", "512", "--speed-time", "60", "--output", archive, info.URL)
		if curl.Run() != nil {
			return "", errors.New("无法下载运行环境。请确认网络连接，或将 " + info.Name + " 放在 %LOCALAPPDATA%\\Shengjian 中重新打开。")
		}
	}
	f, err := os.Open(archive)
	if err != nil {
		return "", err
	}
	h := sha256.New()
	_, err = io.Copy(h, f)
	f.Close()
	if err != nil || hex.EncodeToString(h.Sum(nil)) != info.SHA256 {
		return "", errors.New("下载的运行环境未通过 SHA-256 校验。请检查网络和文件。")
	}
	out := filepath.Join(staging, "core")
	if err = os.Mkdir(out, 0700); err != nil {
		return "", err
	}
	tar := hidden(filepath.Join(tools, "tar.exe"), "-xzf", archive, "-C", out)
	if tar.Run() != nil || !exists(filepath.Join(out, "python", "python.exe")) {
		return "", errors.New("无法展开运行环境。请使用 Windows 10 22H2 或 Windows 11，并检查空间与写入权限。")
	}
	if err = os.Rename(out, base); err != nil && !exists(exe) {
		return "", err
	}
	return exe, nil
}

// Use a separate, immutable directory for each build. Only bundled files are
// written, never files selected in the import panel.
func code(root string) (string, error) {
	entries, err := distribution.ReadDir("App")
	if err != nil {
		return "", err
	}
	h := sha256.New()
	files := map[string][]byte{}
	for _, entry := range entries {
		name := entry.Name()
		data, e := distribution.ReadFile("App/" + name)
		if e != nil {
			return "", e
		}
		fmt.Fprintf(h, "%s %d\n", name, len(data))
		h.Write(data)
		files[name] = data
	}
	digest := hex.EncodeToString(h.Sum(nil))[:20]
	dst := filepath.Join(root, "Studio-"+digest)
	script := filepath.Join(dst, "serve.py")
	valid := func() bool {
		for name, body := range files {
			data, err := os.ReadFile(filepath.Join(dst, name))
			if err != nil || !bytes.Equal(data, body) {
				return false
			}
		}
		return true
	}
	if valid() {
		return script, nil
	}
	tmp, err := os.MkdirTemp(root, ".studio-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(tmp)
	for name, body := range files {
		if err = os.WriteFile(filepath.Join(tmp, name), body, 0600); err != nil {
			return "", err
		}
	}
	if err = os.Rename(tmp, dst); err != nil && !valid() {
		return "", errors.New("安装文件不完整。请移走 " + dst + " 后再打开声笺，声音目录将会保留。")
	}
	return script, nil
}

func open(root, url string) bool {
	for _, env := range []string{"ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"} {
		prefix := os.Getenv(env)
		if prefix == "" {
			continue
		}
		edge := filepath.Join(prefix, "Microsoft", "Edge", "Application", "msedge.exe")
		if !exists(edge) {
			continue
		}
		cmd := exec.Command(edge, "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-extensions",
			"--user-data-dir="+filepath.Join(root, "Browser"), "--app="+url)
		if cmd.Start() == nil {
			cmd.Process.Release()
			return true
		}
	}
	result, _, _ := shell.NewProc("ShellExecuteW").Call(0, uintptr(unsafe.Pointer(ptr("open"))),
		uintptr(unsafe.Pointer(ptr(url))), 0, 0, 1)
	return result > 32
}

func run() error {
	root := filepath.Join(os.Getenv("LOCALAPPDATA"), "Shengjian")
	if override := os.Getenv("SHENGJIAN_HOME"); filepath.IsAbs(override) {
		root = override
	}
	if !filepath.IsAbs(root) {
		return errors.New("无法找到本机应用数据目录。")
	}
	if err := os.MkdirAll(root, 0700); err != nil {
		return err
	}
	script, err := code(root)
	if err != nil {
		return err
	}
	exe, err := python(root)
	if err != nil {
		return err
	}
	cmd := hidden(exe, "-X", "utf8", "-IBu", script)
	cmd.Dir = root
	cmd.Env = append(os.Environ(), "SHENGJIAN_HOME="+root, "SHENGJIAN_BACKEND=cpu")
	pipe, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err = cmd.Start(); err != nil {
		return errors.New("无法启动本机运行环境。请检查 Windows 版本和权限。")
	}
	line := make(chan string, 1)
	go func() {
		s, _ := bufio.NewReader(io.LimitReader(pipe, 256)).ReadString('\n')
		line <- strings.TrimSpace(s)
	}()
	var url string
	select {
	case url = <-line:
	case <-time.After(90 * time.Second):
	}
	if !winReady.MatchString(url) || !open(root, url) {
		cmd.Process.Kill()
		cmd.Wait()
		return errors.New("无法打开本机界面。请确认系统已安装 Edge 或设置了默认浏览器。")
	}
	if err = cmd.Wait(); err != nil {
		return errors.New("本机处理进程意外停止。请重新打开声笺。")
	}
	return nil
}

func main() {
	if err := run(); err != nil {
		alert(err.Error())
	}
}
