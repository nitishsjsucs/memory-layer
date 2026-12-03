//! Memory Layer console shell (Tauri 2).
//!
//! - A menu-bar (tray) icon. Left click toggles the "popover" window under the icon; right click
//!   opens a small menu (Open console, Quit).
//! - Two windows from tauri.conf.json, both hidden at start: "main" (the console) and "popover".
//! - `console_auth` reads memoryd's console token from disk so the web code can call the control
//!   API on 127.0.0.1 with a bearer header.
//! - No Dock icon on macOS (ActivationPolicy::Accessory).
//!
//! Builds with Tauri 2.13 (checked 2 Dec 2026 on macOS 26, Apple silicon).

use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WindowEvent};
use tauri_plugin_positioner::{Position, WindowExt};

const DEFAULT_PORT: &str = "7341";

/// When the popover last hid itself because it lost focus. Clicking the tray icon while the
/// popover is open blurs it first, so without this the same click would hide and re-show it.
#[derive(Default)]
struct PopoverState {
    last_blur_hide: Mutex<Option<Instant>>,
}

#[derive(Serialize)]
struct ConsoleAuth {
    base: String,
    token: String,
}

fn memorylayer_home() -> Option<PathBuf> {
    if let Some(h) = std::env::var_os("MEMORYLAYER_HOME") {
        return Some(PathBuf::from(h));
    }
    std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".memorylayer"))
}

/// Reads `~/.memorylayer/run/console.token` fresh on every call: memoryd rewrites it each time it
/// starts, and the web code calls this again after a 401.
#[tauri::command]
fn console_auth() -> Result<ConsoleAuth, String> {
    let home = memorylayer_home().ok_or_else(|| "cannot find the home folder".to_string())?;
    let path = home.join("run").join("console.token");
    let token = std::fs::read_to_string(&path)
        .map_err(|e| format!("cannot read {}: {e}", path.display()))?
        .trim()
        .to_string();
    if token.is_empty() {
        return Err(format!("{} is empty", path.display()));
    }
    let port = std::env::var("MEMORYLAYER_PORT")
        .ok()
        .filter(|p| p.parse::<u16>().is_ok())
        .unwrap_or_else(|| DEFAULT_PORT.to_string());
    // Loopback only, always.
    Ok(ConsoleAuth { base: format!("http://127.0.0.1:{port}"), token })
}

fn show_main_window(app: &AppHandle) {
    if let Some(popover) = app.get_webview_window("popover") {
        let _ = popover.hide();
    }
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.unminimize();
        let _ = main.show();
        let _ = main.set_focus();
    }
}

/// "Open console" in the popover.
#[tauri::command]
fn show_main(app: AppHandle) {
    show_main_window(&app);
}

#[tauri::command]
fn hide_popover(app: AppHandle) {
    if let Some(w) = app.get_webview_window("popover") {
        let _ = w.hide();
    }
}

fn toggle_popover(app: &AppHandle) {
    let Some(win) = app.get_webview_window("popover") else {
        return;
    };
    if win.is_visible().unwrap_or(false) {
        let _ = win.hide();
        return;
    }
    if let Some(state) = app.try_state::<PopoverState>() {
        if let Ok(last) = state.last_blur_hide.lock() {
            if last.is_some_and(|t| t.elapsed() < Duration::from_millis(250)) {
                return;
            }
        }
    }
    let _ = win.move_window(Position::TrayCenter);
    let _ = win.show();
    let _ = win.set_focus();
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_positioner::init())
        .manage(PopoverState::default())
        .invoke_handler(tauri::generate_handler![console_auth, show_main, hide_popover])
        .setup(|app| {
            // Menu-bar app: no Dock icon, no app switcher entry.
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);

            let open = MenuItem::with_id(app, "open", "Open console", true, None::<&str>)?;
            let separator = PredefinedMenuItem::separator(app)?;
            let quit = MenuItem::with_id(app, "quit", "Quit Memory Layer", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &separator, &quit])?;

            TrayIconBuilder::with_id("memory-layer")
                .icon_templated(tauri::include_image!("./icons/tray.png"))
                .tooltip("Memory Layer")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => show_main_window(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    // Lets the positioner know where the tray icon is, for Position::TrayCenter.
                    tauri_plugin_positioner::on_tray_event(tray.app_handle(), &event);
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        toggle_popover(tray.app_handle());
                    }
                })
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| match event {
            // The popover behaves like a menu: it goes away when you click elsewhere.
            WindowEvent::Focused(false) if window.label() == "popover" => {
                let _ = window.hide();
                if let Some(state) = window.app_handle().try_state::<PopoverState>() {
                    if let Ok(mut last) = state.last_blur_hide.lock() {
                        *last = Some(Instant::now());
                    }
                }
            }
            // Closing the console hides it; the app keeps running in the menu bar.
            WindowEvent::CloseRequested { api, .. } if window.label() == "main" => {
                api.prevent_close();
                let _ = window.hide();
            }
            _ => {}
        })
        .run(tauri::generate_context!())
        .expect("error while running Memory Layer");
}
