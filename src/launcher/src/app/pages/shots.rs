//! egui_kittest checks of the whole window, and the review screenshots (dist RL12/RL14/RL16).
//!
//! Two tiers, so a plain `cargo test` stays GPU-free:
//!
//! * interaction tests drive real frames headlessly (no renderer) and read the page through its
//!   accessibility tree: every page draws in English and Russian, nothing sticks out of the frame
//!   at 800x600, Start with unsaved settings asks, a match row selects, Apply writes the ini;
//! * `review_screenshots` renders PNGs through wgpu (D3D/WARP, the launcher's own fallback path) and
//!   runs only when `MH_UI_REVIEW_DIR` names a directory, which it fills with every page in both
//!   languages. Those are what the user reviews (UI-layout rule). There is deliberately NO committed
//!   baseline: the user looks at the pictures, and a diff against a baseline nobody approved would
//!   only say "different".

use std::path::{Path, PathBuf};

use chrono::{DateTime, Duration as Span, Utc};
use egui::{vec2, Color32, Rect};
use egui_kittest::kittest::{NodeT, Queryable};
use egui_kittest::Harness;

use crate::app::{Accepted, App, Startup, View};
use crate::config::Config;
use crate::i18n::{self, Locale};
use crate::paths::Layout;
use crate::relay::Relay;
use crate::update::Offer;

const PAGES: [View; 6] = [
    View::Play,
    View::Mods,
    View::Settings,
    View::Report,
    View::About,
    View::Diagnostics,
];

fn stamp_dir(t: DateTime<Utc>) -> String {
    t.format("%Y-%m-%dT%H-%M-%SZ").to_string()
}

fn stamp_compact(t: DateTime<Utc>) -> String {
    t.format("%Y%m%dT%H%M%SZ").to_string()
}

struct Fixture {
    app: App,
    game: PathBuf,
    root: PathBuf,
}

#[allow(clippy::too_many_arguments)]
fn write_session(
    logs: &Path,
    ago: Span,
    mid8: &str,
    map: &str,
    mode: &str,
    players: &[&str],
    ai: u32,
    outcome: &str,
    process_dir: &str,
) -> String {
    let t = Utc::now() - ago;
    let name = format!("{}_{mid8}_{map}_{mode}", stamp_dir(t));
    let dir = logs.join(&name);
    std::fs::create_dir_all(&dir).unwrap();
    let json = serde_json::json!({
        "match_id": format!("01a1{mid8}0000000000000000{mid8}"),
        "slot": 0,
        "role": if mode == "client" { "client" } else { "host" },
        "mode": mode,
        "build": "0.2.0+test",
        "map": format!("Maps\\{map}.mpm"),
        "began": stamp_compact(t),
        "ended": if outcome == "running" { String::new() } else { stamp_compact(t + Span::minutes(20)) },
        "reason": "",
        "process_dir": process_dir,
        "players": players,
        "ai_count": ai,
        "outcome": outcome,
    });
    std::fs::write(
        dir.join("session.json"),
        serde_json::to_string_pretty(&json).unwrap(),
    )
    .unwrap();
    std::fs::write(
        dir.join("mh_net.log"),
        "; [build] mh 0.2.0+test\nhello\n".repeat(3),
    )
    .unwrap();
    name
}

/// A launcher over a scratch game folder: a stub `mh.exe`, an install receipt, a Russian pack, an
/// ini beside the exe (portable mode), five matches in the logs root, a relay, an offered update.
fn fixture(tag: &str, with_game: bool) -> Fixture {
    let root = std::env::temp_dir().join(format!("mh_launcher_pages_{tag}"));
    let _ = std::fs::remove_dir_all(&root);
    let game = root.join("Mission Humanity");
    std::fs::create_dir_all(game.join("lang").join("ru")).unwrap();
    std::fs::write(game.join("mh.exe"), b"x").unwrap();
    std::fs::write(
        game.join("lang").join("ru").join("pack.ini"),
        "codepage=1251\n",
    )
    .unwrap();
    std::fs::write(
        game.join(crate::paths::INSTALL_MANIFEST),
        "version\t0.2.0\ntag\tnet\npackage\tmission_humanity_re-0.2.0-net.zip\n\
         installed_at\t2026-10-08T10:00:00Z\n",
    )
    .unwrap();
    std::fs::write(
        game.join("mh_net.ini"),
        "; Mission Humanity configuration\r\n[video]\r\nwindow=borderless\r\nscale=fit\r\n\
         filter=area\r\nvsync=1\r\nfps_limit=0\r\nmouse_clip=1\r\npicker=0\r\n[lang]\r\npack=ru\r\n\
         [net]\r\nforce_relay=0\r\nport=6501\r\n[hud]\r\nnet_indicator=1\r\nnet_indicator_key=Ctrl+Alt+N\r\n\
         [log]\r\nlevel=debug\r\n[mods]\r\n; later wins\r\nenabled=bushes\r\n",
    )
    .unwrap();
    // Two healthy mods, an invalid folder name and a manifest-less one: the Mods page has
    // something honest to show in every state (and the fit test a long name).
    let mod_ini = |id: &str, name: &str, version: &str| {
        std::fs::create_dir_all(game.join("mods").join(id)).unwrap();
        std::fs::write(
            game.join("mods").join(id).join("mod.ini"),
            format!("[mod]\r\nformat=1\r\nid={id}\r\nname={name}\r\nversion={version}\r\n"),
        )
        .unwrap();
    };
    mod_ini("bushes", "Extra bushes", "1.4");
    mod_ini("quiet_guns", "Quiet guns", "0.3");
    std::fs::create_dir_all(game.join("mods").join("Not-A-Valid-Id-For-The-Fit-Check")).unwrap();
    std::fs::create_dir_all(game.join("mods").join("lonely")).unwrap();
    let layout = Layout::rooted(root.join("state"));
    let cfg = Config {
        game_dir: if with_game {
            game.display().to_string()
        } else {
            String::new()
        },
        installed_version: "0.2.0".into(),
        installed_tag: "net".into(),
        discord_client_id: "42".into(),
        // The launcher speaks the language `ui_lang` names (`App::new` installs it), so a test
        // that asks for Russian says so here.
        ui_lang: i18n::locale().code().into(),
        ..Config::default()
    };
    let logs = layout.game_log_root(&game);
    std::fs::create_dir_all(&logs).unwrap();
    let pd = format!("{}_menu_solo", stamp_dir(Utc::now() - Span::days(7)));
    std::fs::create_dir_all(logs.join(&pd)).unwrap();
    write_session(
        &logs,
        Span::hours(1),
        "aabbccdd",
        "krater",
        "host",
        &["you", "Sasha", "Mark"],
        0,
        "desync",
        &pd,
    );
    // The same match as the client saw it: a client never learns the host's name.
    write_session(
        &logs,
        Span::hours(1),
        "aabbccdd",
        "krater",
        "client",
        &["client", "client"],
        0,
        "desync",
        &pd,
    );
    write_session(
        &logs,
        Span::hours(3),
        "11223344",
        "wyspy",
        "host",
        &["you", "Sasha"],
        0,
        "finished",
        &pd,
    );
    write_session(
        &logs,
        Span::hours(26),
        "55667788",
        "mission-6",
        "campaign",
        &["you"],
        0,
        "running",
        &pd,
    );
    write_session(
        &logs,
        Span::days(5),
        "99aabbcc",
        "delta",
        "skirmish",
        &["you"],
        3,
        "finished",
        &pd,
    );

    let mut app = App::new(layout, cfg, View::Play, Startup::default());
    // The start-up check would open a socket; the fixture answers for it.
    app.startup_done = true;
    // A release build bakes MH_UPDATE_BASE_URL in, which turns the RL9 silent update on: its fetch
    // job keeps the window repainting and kittest's run() hits max_steps (the launcher-v0.2.0-rc8 CI
    // red). The pictures are of a settled page, so the fixture switches it off.
    app.auto.enabled = false;
    app.relay = Some(Relay {
        addr: "203.0.113.9:7100".into(),
        key: "open".into(),
    });
    app.relay_from = "0.2.1".into();
    app.accepted = Accepted {
        version: "0.2.1".into(),
        issued_at: "2026-10-05T00:00:00Z".into(),
        notes_url: "https://example.invalid/notes/0.2.1".into(),
    };
    app.offer = Some(Offer {
        game: Some("0.2.1".into()),
        age_days: Some(3),
        ..Offer::default()
    });
    // Every page polls the catalog, not just Mods. Settle the real fixture scan before the
    // first frame so kittest never depends on when the worker thread gets scheduled.
    prime_mods(&mut app);
    Fixture { app, game, root }
}

fn harness(app: App) -> Harness<'static, App> {
    Harness::builder()
        .with_size(vec2(800.0, 600.0))
        .with_pixels_per_point(1.0)
        .build_ui_state(|ui, app: &mut App| app.show(ui), app)
}

fn harness_wgpu(app: App) -> Harness<'static, App> {
    harness_wgpu_sized(app, 600.0)
}

/// The same, in a window `height` points tall: a Settings page scrolls inside its frame at
/// 800x600, so a review picture of the WHOLE page needs more room.
fn harness_wgpu_sized(app: App, height: f32) -> Harness<'static, App> {
    Harness::builder()
        .with_size(vec2(800.0, height))
        .with_pixels_per_point(1.0)
        // kittest's default (`PREDICTABLE`) filters textures in the shader, which ignores the
        // sampler's wrap mode -- the 16 px grid and hazard tiles would not repeat. The launcher's
        // real renderer samples in hardware, so the review pictures do too.
        .with_render_options(eframe::egui_wgpu::RendererOptions {
            predictable_texture_filtering: false,
            ..eframe::egui_wgpu::RendererOptions::PREDICTABLE
        })
        .wgpu()
        .build_ui_state(|ui, app: &mut App| app.show(ui), app)
}

fn cleanup(f: &Fixture) {
    let _ = std::fs::remove_dir_all(&f.root);
}

// ---- interaction (no GPU) ------------------------------------------------------------------------

#[test]
fn every_page_draws_in_both_languages() {
    for loc in Locale::ALL {
        i18n::set_locale(loc);
        for page in PAGES {
            let mut f = fixture(&format!("draw_{}_{page:?}", loc.code()), true);
            f.app.view = page;
            let root = f.root.clone();
            let mut h = harness(f.app);
            h.run();
            let _ = std::fs::remove_dir_all(root);
        }
    }
    i18n::set_locale(Locale::En);
}

/// The two review complaints, as an assertion: nothing the player can see or click sticks out past
/// the right edge of the frame (a Russian button used to hang out of it), on any page, either
/// language, at the smallest window the launcher allows.
#[test]
fn nothing_sticks_out_of_the_frame_at_800x600() {
    // The window is 800 wide, 18 px of space, then the frame's 10 px border: 772 is the last pixel
    // of the green panel's outer edge.
    const RIGHT: f32 = 800.0 - 18.0 - 10.0;
    for loc in Locale::ALL {
        i18n::set_locale(loc);
        for page in PAGES {
            let tag = if page == View::Mods {
                format!("fit_{}_{page:?}_{}", loc.code(), "long_path_".repeat(6))
            } else {
                format!("fit_{}_{page:?}", loc.code())
            };
            let mut f = fixture(&tag, true);
            f.app.view = page;
            if page == View::Mods {
                stress_mod_metadata(&mut f.app);
            }
            // Include the save bar on every page, without discarding the edit on first draw.
            f.app.ensure_model();
            f.app.model.set("video.window", "windowed");
            assert!(f.app.model.is_dirty());
            let root = f.root.clone();
            let mut h = harness(f.app);
            h.run();
            assert!(h.state().model.is_dirty());
            assert!(h.state().mods_job.is_none());
            if page == View::Mods {
                assert_eq!(h.state().mods.pending.ids, vec!["bushes"]);
                // Both the active and available stressed rows must reach the surface.
                assert_eq!(h.query_all_by_label_contains(&"W".repeat(8)).count(), 2);
            }
            if page == View::Settings {
                for tab in ["display", "gameplay", "multiplayer", "updates"] {
                    h.state_mut().settings_state.subtab = tab.into();
                    h.run();
                    assert_fits(&h, RIGHT, &format!("settings/{tab} {}", loc.code()));
                }
            }
            if page == View::Diagnostics {
                // Re-verify / Roll back are not drawn yet, but when RL9 supplies them they sit in
                // this row: the widest label in the widest language.
            }
            assert_fits(&h, RIGHT, &format!("{page:?} {}", loc.code()));
            let _ = std::fs::remove_dir_all(root);
        }
    }
    i18n::set_locale(Locale::En);
}

fn assert_fits(h: &Harness<'_, App>, right: f32, what: &str) {
    let mut bad = Vec::new();
    for n in h.root().children_recursive() {
        // `Node::rect` panics for a node with no bounds; those have no extent to check.
        let Some(b) = n.accesskit_node().bounding_box() else {
            continue;
        };
        let r = Rect::from_min_max(
            egui::pos2(b.x0 as f32, b.y0 as f32),
            egui::pos2(b.x1 as f32, b.y1 as f32),
        );
        // Only things with an extent: skip the window itself and zero-size accessibility nodes.
        if r.width() < 1.0 || r.height() < 1.0 || r.width() >= 799.0 {
            continue;
        }
        // The menu column is not in the frame.
        if r.right() <= 220.0 {
            continue;
        }
        if r.right() > right + 0.5 {
            bad.push(format!(
                "{:?} right edge {:.1} > {right} ({:?})",
                n.accesskit_node().label(),
                r.right(),
                r
            ));
        }
    }
    assert!(bad.is_empty(), "{what}: sticks out of the frame:\n{bad:#?}");
}

/// Steps the harness until the launch's background job has ended (bounded at ~5 s), then runs it
/// to idle: run() alone gives up after max_steps while a job is still repainting.
fn settle(h: &mut Harness<'static, App>) {
    for _ in 0..500 {
        h.step();
        if h.state().job.is_none() {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    h.run();
}

#[test]
fn start_game_with_unsaved_settings_asks_and_the_three_answers_do_what_they_say() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("start_prompt", true);
    f.app.view = View::Settings;
    // This test is about the prompt, not RL4: keep the launch from moving the fixture's portable
    // ini (a legacy folder the migration would otherwise tidy) out from under the assertions.
    f.app.auto.migrate_failed = true;
    // A launch with an update source runs its manifest fetch as a job, which repaints until it ends
    // (a release build bakes MH_UPDATE_BASE_URL in). Keep that fetch off the network and step the
    // harness until that job has ended (settle) before asking for an idle frame.
    f.app.config.update_base_url = "http://127.0.0.1:9/".into();
    let ini = f.game.join("mh_net.ini");
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    h.get_by_label("Windowed").click();
    h.run();
    assert!(h.state().model.is_dirty());
    // A game that cannot start (the stub `mh.exe` is not a program) -- what matters is that the
    // press asked first.
    h.get_by_label("Start game").click();
    h.run();
    assert!(h.state().start_prompt, "pressing Start with edits asks");
    assert!(h.query_by_label_contains("You changed settings").is_some());
    assert!(h.state().session.is_none(), "nothing started yet");

    // Cancel: back to the page, edits intact.
    h.get_by_label("Cancel").click();
    h.run();
    assert!(!h.state().start_prompt);
    assert!(h.state().model.is_dirty());

    // Apply from the prompt writes the ini, and then the launch is attempted.
    h.get_by_label("Start game").click();
    h.run();
    // Two "Apply" buttons now: the page's footer and the prompt's, which is drawn last.
    h.query_all_by_label("Apply").last().unwrap().click();
    settle(&mut h);
    assert!(!h.state().start_prompt);
    assert!(!h.state().model.is_dirty());
    let text = std::fs::read_to_string(&ini).unwrap();
    assert!(text.contains("window=windowed"), "{text}");
    assert!(text.contains("; Mission Humanity configuration"));

    // Discard drops the edit and launches.
    h.get_by_label("Borderless").click();
    h.run();
    assert!(h.state().model.is_dirty());
    h.get_by_label("Start game").click();
    h.run();
    h.get_by_label("Discard").click();
    settle(&mut h);
    assert!(!h.state().start_prompt);
    assert!(!h.state().model.is_dirty());
    assert!(
        std::fs::read_to_string(&ini)
            .unwrap()
            .contains("window=windowed"),
        "discard must not write"
    );
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn unsaved_settings_show_apply_on_every_page_and_closing_asks() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("save_bar", true);
    f.app.view = View::Settings;
    f.app.auto.migrate_failed = true;
    let ini = f.game.join("mh_net.ini");
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    assert!(
        h.query_by_label_contains("unsaved change").is_none(),
        "clean: no save bar"
    );
    h.get_by_label("Windowed").click();
    h.run();
    // Away from Settings, the edit is still one click from saved.
    h.state_mut().view = View::About;
    h.run();
    assert!(h.query_by_label_contains("1 unsaved change").is_some());
    h.get_by_label("Apply").click();
    h.run();
    assert!(!h.state().model.is_dirty());
    assert!(std::fs::read_to_string(&ini)
        .unwrap()
        .contains("window=windowed"));
    assert!(h.query_by_label_contains("unsaved change").is_none());

    // Closing with an edit pending asks; Cancel keeps it, Discard drops it and closes.
    h.state_mut().view = View::Settings;
    h.run();
    h.get_by_label("Borderless").click();
    h.run();
    h.state_mut().close_prompt = true;
    h.run();
    assert!(h
        .query_by_label_contains("before closing the launcher")
        .is_some());
    h.get_by_label("Cancel").click();
    h.run();
    assert!(!h.state().close_prompt && h.state().model.is_dirty());
    h.state_mut().close_prompt = true;
    h.run();
    h.get_by_label("Discard").click();
    h.run();
    assert!(h.state().close_confirmed && !h.state().model.is_dirty());
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn start_is_blocked_with_a_reason_while_busy_or_without_a_game_folder() {
    i18n::set_locale(Locale::En);
    let f = fixture("start_blocked", false);
    let h = harness(f.app);
    assert_eq!(
        h.state().start_blocked(),
        Some("Choose the game folder first.")
    );
    let _ = std::fs::remove_dir_all(f.root);
    let mut f = fixture("start_blocked2", true);
    assert_eq!(f.app.start_blocked(), None);
    f.app.model.load(
        Some(b"[net]\r\nport=6501\r\n"),
        &crate::settings::model::MapStore::default(),
    );
    f.app.model.set("net.port", "22");
    assert!(f.app.start_blocked().is_some(), "invalid edits block Start");
    cleanup(&f);
}

#[test]
fn the_report_page_lists_matches_host_first_and_a_click_picks_one() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("report_pick", true);
    f.app.view = View::Report;
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    let rows = h.state().matches.clone();
    // Five session folders, but the client's copy of the first match collapses into the host's.
    assert_eq!(rows.len(), 4, "{rows:#?}");
    let krater = rows.iter().find(|r| r.map == "krater").unwrap();
    assert_eq!(krater.players, ["you", "Sasha", "Mark"], "the host's names");
    assert_eq!(krater.outcome, crate::report::MatchOutcome::Desync);
    // `running`, no game alive: a crash.
    let m6 = rows.iter().find(|r| r.map == "mission-6").unwrap();
    assert_eq!(m6.outcome, crate::report::MatchOutcome::Crash);
    assert!(h.query_all_by_label_contains("desync").count() >= 1);
    assert!(h.query_all_by_label_contains("crash").count() >= 1);
    // Select the crash row.
    h.get_by_label_contains(&m6.dir).click();
    h.run();
    assert_eq!(h.state().session_pick.as_deref(), Some(m6.dir.as_str()));
    assert!(h.state().chosen_session_dir().unwrap().ends_with(&m6.dir));
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn a_reported_crash_gets_its_flag_when_dismissed() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("dismiss", true);
    let logs = f.app.log_root().unwrap();
    let marker = logs.join("mh_crash_0000000000000001.marker");
    std::fs::write(
        &marker,
        "mh_crash=1\ncode=c0000005\npid=42\ntid=7\nmodule=mh.dll\noffset=0x10\nmatch_id=\nwhen=20261008T100000Z\nbuild=0.2.0\n",
    )
    .unwrap();
    f.app.marker = Some(crate::crash::Marker::read(&marker).unwrap());
    f.app.marker_path = Some(marker.clone());
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    assert!(h.query_by_label("THE GAME CRASHED").is_some());
    h.get_by_label("Dismiss").click();
    h.run();
    assert!(crate::report::is_reported(&marker));
    assert!(logs
        .join("mh_crash_0000000000000001.marker.reported")
        .is_file());
    assert!(h.state().marker.is_none());
    assert!(h.query_by_label("THE GAME CRASHED").is_none());
    let _ = std::fs::remove_dir_all(root);
}

/// The RL5 contract, send half: when the report that carried a crash marker is sent, the marker gets
/// its `.reported` sibling -- and a report that did not carry it leaves it unflagged.
#[test]
fn a_sent_report_flags_the_markers_it_carried_and_only_those() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("sent_flags", true);
    let logs = f.app.log_root().unwrap();
    let carried = logs.join("mh_crash_00000000000000a1.marker");
    let other = logs.join("mh_crash_00000000000000b2.marker");
    for p in [&carried, &other] {
        std::fs::write(p, "mh_crash=1\n").unwrap();
    }
    let zip = f.root.join("r.zip");
    f.app.built = Some(crate::report::Built {
        zip: zip.clone(),
        entries: Vec::new(),
        bytes: 0,
        meta: String::new(),
        markers: vec![carried.clone()],
    });
    // Another zip was sent: nothing is flagged.
    f.app.mark_sent_markers(&f.root.join("elsewhere.zip"));
    assert!(!crate::report::is_reported(&carried));
    f.app.mark_sent_markers(&zip);
    assert!(crate::report::is_reported(&carried));
    assert!(!crate::report::is_reported(&other));
    cleanup(&f);
}

#[test]
fn russian_relabels_every_menu_entry_and_the_version_line_keeps_the_channel_name() {
    i18n::set_locale(Locale::Ru);
    let f = fixture("ru_menu", true);
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    for label in [
        "Играть",
        "Настройки",
        "Сообщить о проблеме",
        "О программе",
        "Диагностика",
    ] {
        assert!(h.query_by_label(label).is_some(), "{label}");
    }
    assert!(h.query_by_label("Start game").is_none());
    // Channel names are names: `stable` and `latest` in Russian too, version line included.
    for name in ["stable", "latest"] {
        assert_eq!(i18n::tr_in(Locale::Ru, &format!("channel.{name}")), name);
        assert_eq!(
            i18n::tr_in(Locale::Ru, &format!("setting.launcher.channel.opt.{name}")),
            name
        );
    }
    assert_eq!(
        i18n::trf_in(
            Locale::Ru,
            "app.version_line",
            &[("version", "0.2.0"), ("channel", "stable")]
        ),
        "v0.2.0 · stable"
    );
    // ... and the renamed setting.
    assert_eq!(
        i18n::tr_in(Locale::En, "setting.video.filter"),
        "Scaling filter"
    );
    assert_eq!(
        i18n::tr_in(Locale::Ru, "setting.video.filter"),
        "Фильтр масштабирования"
    );
    i18n::set_locale(Locale::En);
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn the_badges_sit_on_the_row_of_their_setting() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("badges", true);
    f.app.view = View::Settings;
    // No shipped Display row is experimental any more, so the pills are checked on a synthetic registry
    // row (experimental + restart), exactly the shape the old picker row had.
    let mut doc: serde_json::Value =
        serde_json::from_str(crate::settings::schema::GAME_SCHEMA_JSON).unwrap();
    doc["settings"]
        .as_array_mut()
        .unwrap()
        .push(serde_json::json!({
            "section": "video", "key": "zoom_snap", "type": "bool", "default": 0,
            "label": "video.zoom_snap", "subtab": "display", "options": [],
            "experimental": true, "restart": true, "pending": false
        }));
    f.app.model = crate::settings::model::Model::new(
        crate::settings::schema::Schema::from_json(
            &doc.to_string(),
            Some(crate::settings::schema::LAUNCHER_SCHEMA_JSON),
        )
        .unwrap(),
    );
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    // The synthetic row is experimental and restart-flagged; its Off/On control and the pill must be
    // on the same line (their vertical centres within a few pixels).
    // (video.ui_scale is the one shipped experimental Display row, so pick the pill on the synthetic row.)
    let zoom_y = h.get_by_label("Zoom snap").rect().center().y;
    let pill = h
        .query_all_by_label("EXPERIMENTAL")
        .map(|n| n.rect())
        .min_by(|a, b| {
            (a.center().y - zoom_y)
                .abs()
                .total_cmp(&(b.center().y - zoom_y).abs())
        })
        .unwrap();
    // No per-row restart pill any more (user 2026-10-14): the page says it once, above the rows.
    assert!(h.query_by_label("next game start").is_none());
    assert_eq!(
        h.query_all_by_label("Changes apply at the next game start.")
            .count(),
        1
    );
    let on = h
        .root()
        .children_recursive()
        .filter(|n| n.accesskit_node().label().as_deref() == Some("On"))
        .map(|n| n.rect())
        .min_by(|a, b| {
            (a.center().y - pill.center().y)
                .abs()
                .total_cmp(&(b.center().y - pill.center().y).abs())
        })
        .unwrap();
    assert!(
        (pill.center().y - on.center().y).abs() < 6.0,
        "EXPERIMENTAL {pill:?} is not on the line of its control {on:?}"
    );
    // The pill follows the control straight away, on the same line -- not in a column at the far
    // right edge.
    assert!(
        pill.left() > on.right() && pill.left() - on.right() < 40.0,
        "the pill hugs its control: control {on:?}, pill {pill:?}"
    );
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn a_staged_launcher_asks_to_restart_and_later_answers_it() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("restart_modal", true);
    let root = f.root.clone();
    f.app.auto.pending_restart = Some(crate::update::StagedLauncher {
        version: "0.2.1".into(),
        // not a file: the Drop commit at the end must find nothing to replace
        candidate: root.join("never_written.exe"),
    });
    let mut h = harness(f.app);
    h.run();
    assert!(h
        .query_by_label_contains("Launcher 0.2.1 is installed")
        .is_some());
    assert!(h.query_by_label("Restart now").is_some());
    h.get_by_label("Later").click();
    h.run();
    assert_eq!(h.state().restart_prompt(), None);
    assert!(h.query_by_label("Restart now").is_none());
    assert!(
        h.state().auto.pending_restart.is_some(),
        "Later keeps it staged"
    );
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn diagnostics_offers_reverify_for_an_installed_game() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("diag_repair", true);
    f.app.view = View::Diagnostics;
    let root = f.root.clone();
    assert!(f.app.repair_actions().is_some_and(|r| r.reverify));
    let mut h = harness(f.app);
    h.run();
    assert!(h.query_by_label("Re-verify game files").is_some());
    let _ = std::fs::remove_dir_all(root);
}

/// Fill the Mods page's state synchronously (a real scan would land on a later frame): the
/// fixture's catalog, and the ini's list as the pending baseline. `ensure_mods` would start a
/// job; priming makes the click-assert cycles deterministic.
fn prime_mods(app: &mut App) {
    let Some(dir) = app.game_dir() else {
        return;
    };
    app.mods.catalog = crate::mods::scan(&dir);
    let (ini, _) = crate::cfgdir::ini_path(&app.layout, &dir);
    assert!(app.mods_job.is_none(), "prime before a worker is started");
    let bytes = crate::settings::ini_io::read_file(&ini)
        .expect("read fixture ini")
        .expect("fixture ini exists");
    app.mods.reloaded(Some(&bytes));
    app.mods_scanned_for = Some(dir);
}

// Maximum legal metadata on both active and available rows.
fn stress_mod_metadata(app: &mut App) {
    for e in &mut app.mods.catalog.entries {
        if e.id == "bushes" || e.id == "quiet_guns" {
            e.name = "W".repeat(64);
            e.version = "9".repeat(64);
        }
    }
}

#[test]
fn mods_active_limit_warns_without_changing_the_requested_list() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("mods_limit", true);
    f.app.view = View::Mods;
    f.app.mods.pending.ids = (0..crate::mods::ENABLED_MAX)
        .map(|i| format!("missing_{i}"))
        .collect();
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    assert!(h.query_by_label(crate::i18n::tr("mods.too_many")).is_none());
    h.state_mut().mods.pending.ids.push("missing_extra".into());
    h.run();
    assert!(h.query_by_label(crate::i18n::tr("mods.too_many")).is_some());
    assert_eq!(h.state().mods.pending.ids.len(), 65);
    assert_eq!(h.state().mods.pending.ids.last().unwrap(), "missing_extra");
    let _ = std::fs::remove_dir_all(root);
}

/// The page's whole job, end to end: enable, reorder (later wins), Apply, and the ini on disk
/// carries the new list while every unrelated byte survives the splice.
#[test]
fn the_mods_page_orders_priorities_and_persists_the_selection() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("mods_order", true);
    let ini = f.game.join("mh_net.ini");
    let root = f.root.clone();
    f.app.view = View::Mods;
    assert_eq!(f.app.mods.pending.ids, vec!["bushes"]);
    let mut h = harness(f.app);
    h.run();
    // Installed and not active. A fresh enable goes to the END: later wins, so it is the top
    // priority right away.
    h.get_by_label("Quiet guns").click();
    h.run();
    assert_eq!(h.state().mods.pending.ids, vec!["bushes", "quiet_guns"]);
    // Moving "bushes" down RAISES it (later wins): bushes is now last and takes their
    // shared files; quiet_guns, now first, is the one overridden.
    h.query_all_by_label("Down").next().unwrap().click();
    h.run();
    assert_eq!(h.state().mods.pending.ids, vec!["quiet_guns", "bushes"]);
    assert!(h.state().mods.is_dirty());
    assert!(h
        .query_by_label_contains("Mod selection: not applied yet")
        .is_some());
    h.get_by_label("Apply").click();
    h.run();
    assert!(!h.state().mods.is_dirty());
    let text = std::fs::read_to_string(&ini).unwrap();
    assert!(text.contains("enabled=quiet_guns,bushes"), "{text}");
    // Every unrelated byte survived: the header comment, other sections, the [mods] comment.
    assert!(text.contains("; Mission Humanity configuration"), "{text}");
    assert!(text.contains("[hud]\r\nnet_indicator=1"), "{text}");
    assert!(text.contains("; later wins"), "{text}");
    let _ = std::fs::remove_dir_all(root);
}

/// A hand-edited list may name a folder that is not there: it SHOWS, with its reason, until the
/// player unticks it -- and the rewrite that removes it is still byte-preserving.
#[test]
fn a_missing_enabled_mod_stays_visible_until_the_player_removes_it() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("mods_missing", true);
    let ini = f.game.join("mh_net.ini");
    let root = f.root.clone();
    std::fs::write(
        &ini,
        "; Mission Humanity configuration\r\n[video]\r\nwindow=borderless\r\n\
         [mods]\r\nenabled=bushes,ghost\r\n",
    )
    .unwrap();
    f.app.view = View::Mods;
    prime_mods(&mut f.app);
    assert_eq!(f.app.mods.pending.ids, vec!["bushes", "ghost"]);
    let mut h = harness(f.app);
    h.run();
    assert!(
        h.query_by_label("ghost").is_some(),
        "the missing id stays visible"
    );
    // Unticking the ghost is how it leaves the list; the healthy mod is untouched.
    h.get_by_label("ghost").click();
    h.run();
    assert_eq!(h.state().mods.pending.ids, vec!["bushes"]);
    h.get_by_label("Apply").click();
    h.run();
    let text = std::fs::read_to_string(&ini).unwrap();
    assert!(text.contains("enabled=bushes"), "{text}");
    assert!(!text.contains("ghost"), "{text}");
    let _ = std::fs::remove_dir_all(root);
}

/// Graceful without a game (the shared hint) and graceful with a game that has no mods at all.
#[test]
fn the_mods_page_without_a_game_or_without_mods_stays_calm() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("mods_nogame", false);
    f.app.view = View::Mods;
    let root = f.root.clone();
    let mut h = harness(f.app);
    h.run();
    assert!(h.query_by_label_contains("No game folder").is_some());
    let _ = std::fs::remove_dir_all(root);

    let mut f = fixture("mods_empty", true);
    let root = f.root.clone();
    std::fs::remove_dir_all(f.game.join("mods")).unwrap();
    std::fs::write(
        f.game.join("mh_net.ini"),
        "; Mission Humanity configuration\r\n[video]\r\nwindow=borderless\r\n",
    )
    .unwrap();
    f.app.view = View::Mods;
    prime_mods(&mut f.app);
    let mut h = harness(f.app);
    h.run();
    assert!(h.query_by_label_contains("No mods here yet").is_some());
    let _ = std::fs::remove_dir_all(root);
}

#[test]
fn the_report_lists_sessions_from_both_log_roots_without_duplicates() {
    i18n::set_locale(Locale::En);
    let mut f = fixture("both_roots", true);
    let roots = f.app.log_roots();
    assert_eq!(roots.len(), 2, "{roots:?}");
    let before = crate::report::session_dirs_in(&roots).len();
    // A session only the config-dir logs has (a hand launch / a migrated one), and a copy of one
    // the launcher root already has.
    let extra = roots[1].join("2026-10-08T23-00-00Z_deadbeef_hand_host");
    std::fs::create_dir_all(&extra).unwrap();
    let existing = crate::report::session_dirs_in(&roots[..1])[0]
        .file_name()
        .unwrap()
        .to_owned();
    std::fs::create_dir_all(roots[1].join(existing)).unwrap();
    assert_eq!(crate::report::session_dirs_in(&roots).len(), before + 1);
    f.app.refresh_matches(true);
    assert!(f.app.matches.iter().any(|m| m.dir.contains("deadbeef")));
    let _ = std::fs::remove_dir_all(&f.root);
}

#[test]
fn windows_only_crash_memory_consent_is_visible_and_operable_in_both_languages() {
    for locale in Locale::ALL {
        for historical in [false, true] {
            i18n::set_locale(locale);
            let tag = format!("wer_consent_{}_{historical}", locale.code());
            let mut fixture = fixture(&tag, true);
            let root = fixture.root.clone();
            fixture.app.view = View::Report;
            fixture.app.dump = None;
            fixture.app.last_run = None;
            if historical {
                fixture.app.refresh_matches(true);
                let session = fixture.app.chosen_session_dir().unwrap();
                let logs = session.parent().unwrap();
                let facts = crate::report::session_facts(logs, &session);
                std::fs::write(
                    logs.join("mh_crash_wer_consent.marker"),
                    format!(
                        "mh_crash=1\npid=42\nmatch_id={}\nwhen={}\n",
                        facts.match_id, facts.start
                    ),
                )
                .unwrap();
            } else {
                fixture.app.last_run = Some(crate::launch::Finished {
                    outcome: crate::launch::Outcome::Crash(0xC000_0409),
                    seconds: 2.0,
                    process: None,
                });
            }
            fixture.app.include_dump = false;
            let review = std::env::var_os("MH_UI_REVIEW_DIR").map(PathBuf::from);
            let mut h = if review.is_some() {
                harness_wgpu(fixture.app)
            } else {
                harness(fixture.app)
            };
            h.run();
            // Report's existing long evidence section is below the fold at800x600.
            h.get_by_label(crate::i18n::tr("report.include_snapshots"))
                .scroll_to_me();
            h.run();
            let checkbox = h.get_by_label(crate::i18n::tr("report.include_snapshots"));
            assert!(checkbox.rect().min.y >= 0.0 && checkbox.rect().max.y <= 600.0);
            checkbox.click();
            h.run();
            assert!(h.state().include_dump);
            if let Some(dir) = review {
                std::fs::create_dir_all(&dir).unwrap();
                save(&mut h, &dir, &format!("report_windows_{tag}"));
            }
            drop(h);
            let _ = std::fs::remove_dir_all(root);
        }
    }
    i18n::set_locale(Locale::En);
}

// ---- screenshots (opt-in) ------------------------------------------------------------------------

fn save(h: &mut Harness<'_, App>, dir: &Path, name: &str) {
    h.run();
    let img = h.render().expect("render");
    assert_eq!(img.width(), 800);
    assert!(img.height() >= 600);
    let near = |p: [u8; 4], c: Color32| {
        (i32::from(p[0]) - i32::from(c.r())).abs() < 12
            && (i32::from(p[1]) - i32::from(c.g())).abs() < 12
            && (i32::from(p[2]) - i32::from(c.b())).abs() < 12
    };
    assert!(
        img.pixels().any(|p| near(p.0, crate::theme::GRID)),
        "{name}: no phosphor panel"
    );
    img.save(dir.join(format!("{name}.png"))).expect("save png");
}

#[test]
fn review_screenshots() {
    let Some(dir) = std::env::var_os("MH_UI_REVIEW_DIR") else {
        eprintln!("MH_UI_REVIEW_DIR not set -- skipping the PNG render");
        return;
    };
    let dir = PathBuf::from(dir);
    std::fs::create_dir_all(&dir).unwrap();
    for loc in Locale::ALL {
        i18n::set_locale(loc);
        let code = loc.code();
        let shot = |name: &str, with_game: bool, f: &dyn Fn(&mut App)| {
            let mut fx = fixture(&format!("shot_{name}_{code}"), with_game);
            f(&mut fx.app);
            let root = fx.root.clone();
            let mut h = harness_wgpu(fx.app);
            save(&mut h, &dir, &format!("{name}_{code}"));
            let _ = std::fs::remove_dir_all(root);
        };
        shot("settings_bindings", true, &|a| {
            a.view = View::Settings;
            a.settings_state.subtab = "bindings".into();
        });
        shot("settings_bindings_modifiers", true, &|a| {
            a.view = View::Settings;
            a.settings_state.subtab = "bindings".into();
            a.settings_state.bindings.category = "modifiers".into();
        });
        // Whole-page pictures of the Settings tabs and the Diagnostics page.
        let shot_tall = |name: &str, f: &dyn Fn(&mut App)| {
            let mut fx = fixture(&format!("shot_{name}_{code}"), true);
            f(&mut fx.app);
            let root = fx.root.clone();
            let mut h = harness_wgpu_sized(fx.app, 1000.0);
            save(&mut h, &dir, &format!("{name}_{code}"));
            let _ = std::fs::remove_dir_all(root);
        };
        shot("play", true, &|_| {});
        shot("play_nogame", false, &|_| {});
        shot("play_crash", true, &|a| {
            let m = crate::crash::Marker::parse(
                "mh_crash=1\ncode=c0000005\npid=42\ntid=7\nmodule=mh.dll\noffset=0x175b0\nwhen=20261008T100000Z\nbuild=0.2.0\n",
            )
            .unwrap();
            a.marker = Some(m);
            a.last_run = Some(crate::launch::Finished {
                outcome: crate::launch::Outcome::Crash(0xC000_0005),
                seconds: 412.0,
                process: None,
            });
        });
        for tab in ["display", "gameplay", "multiplayer", "updates"] {
            shot_tall(&format!("settings_{tab}"), &|a| {
                a.view = View::Settings;
                a.settings_state.subtab = tab.into();
            });
            // The same page with the descriptions inline (the Compact / Detailed switch).
            shot_tall(&format!("settings_{tab}_detailed"), &|a| {
                a.view = View::Settings;
                a.settings_state.subtab = tab.into();
                a.settings_state.detailed = true;
            });
        }
        // The dependent rows (visible_if, indented) with their parent off and on.
        for (name, tab, edits) in [
            (
                "settings_display_deps_off",
                "display",
                &[("ui.bigmap", "0")][..],
            ),
            (
                "settings_gameplay_deps_off",
                "gameplay",
                &[
                    ("net.turret_reload_realtime_fix", "0"),
                    ("net.mother_free_build", "0"),
                ][..],
            ),
            (
                "settings_gameplay_deps_on",
                "gameplay",
                &[
                    ("net.turret_reload_realtime_fix", "1"),
                    ("net.mother_free_build", "1"),
                ][..],
            ),
            (
                "settings_multiplayer_deps_off",
                "multiplayer",
                &[("hud.net_indicator", "0")][..],
            ),
        ] {
            shot_tall(name, &|a| {
                a.view = View::Settings;
                a.settings_state.subtab = tab.into();
                a.ensure_model();
                for (k, v) in edits {
                    a.model.set(k, v);
                }
            });
        }
        shot("mods_800x600", true, &|a| {
            a.view = View::Mods;
            stress_mod_metadata(a);
            a.mods.pending.enable("quiet_guns");
        });
        shot_tall("mods", &|a| {
            a.view = View::Mods;
        });
        shot_tall("mods_dirty", &|a| {
            a.view = View::Mods;
            a.mods.pending.enable("quiet_guns");
            a.mods.pending.move_row(0, 1);
        });
        shot("mods_nogame", false, &|a| a.view = View::Mods);
        shot_tall("diagnostics_detailed", &|a| {
            a.view = View::Diagnostics;
            a.settings_state.detailed = true;
        });
        shot("settings_errors", true, &|a| {
            a.view = View::Settings;
            a.settings_state.subtab = "multiplayer".into();
            a.ensure_model();
            a.model.set("net.port", "22");
            a.model.set("launcher.relay_mode", "custom");
            a.model.set("video.window", "windowed");
        });
        shot("start_prompt", true, &|a| {
            a.view = View::Settings;
            a.ensure_model();
            a.model.set("video.window", "windowed");
            a.start_prompt = true;
        });
        shot("save_bar_play", true, &|a| {
            a.ensure_model();
            a.model.set("video.window", "windowed");
        });
        shot("close_prompt", true, &|a| {
            a.view = View::Settings;
            a.ensure_model();
            a.model.set("video.window", "windowed");
            a.close_prompt = true;
        });
        shot("report", true, &|a| {
            a.view = View::Report;
            a.refresh_matches(true);
            if let Some(r) = a.matches.iter().find(|r| r.map == "mission-6") {
                a.session_pick = Some(r.dir.clone());
            }
            // The crash that belongs to the picked match rides along; an older one does not.
            let logs = a.log_root().unwrap();
            let mid = a
                .matches
                .iter()
                .find(|r| r.map == "mission-6")
                .map(|r| r.match_id.clone())
                .unwrap_or_default();
            std::fs::write(
                logs.join("mh_crash_00000000000000aa.marker"),
                format!("mh_crash=1\ncode=c0000005\npid=42\ntid=7\nmodule=mh.dll\noffset=0x10\nmatch_id={mid}\nwhen=20261007T090000Z\nbuild=0.2.0\n"),
            )
            .unwrap();
            a.description = if loc == Locale::Ru {
                "Игра вылетела на шестой миссии.".into()
            } else {
                "The game crashed on mission 6.".into()
            };
        });
        shot("report_consent", true, &|a| {
            a.view = View::Report;
            a.consent = Some(crate::upload::Prepared {
                zip: PathBuf::from("C:\\Users\\player\\AppData\\Local\\MissionHumanity\\reports\\mh_report_20261008T220000Z.zip"),
                bytes: vec![0; 2_400_000],
                sha256: "9f2c".repeat(16),
                entries: vec![
                    ("report.json".into(), 1_820),
                    ("description.txt".into(), 31),
                    ("logs/2026-10-08T20-10-02Z_aabbccdd_krater_host/mh_net.log".into(), 612_403),
                    ("config/mh_net.ini".into(), 402),
                ],
                description: "The game crashed on mission 6.".into(),
                meta: "{}".into(),
                destination: "https://reports.example.invalid/v1/reports".into(),
            });
        });
        shot("about", true, &|a| a.view = View::About);
        shot("about_license", true, &|a| {
            a.view = View::About;
            a.about_doc = Some(super::about::Doc::License);
        });
        shot_tall("diagnostics", &|a| a.view = View::Diagnostics);
        shot("restart_prompt", true, &|a| {
            a.auto.pending_restart = Some(crate::update::StagedLauncher {
                version: "0.2.1".into(),
                candidate: PathBuf::from("never_written.exe"),
            });
        });
    }
    i18n::set_locale(Locale::En);
}
