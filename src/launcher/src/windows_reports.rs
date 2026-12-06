//! Read-only Windows crash evidence. Event 1000 binds path + PID + creation time;
//! WER files/event 1001 join only through that event's report identifier.
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{File, OpenOptions};
use std::io::Read;
use std::os::windows::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use windows_sys::Win32::Foundation::{GetLastError, FILETIME, HANDLE};
use windows_sys::Win32::System::EventLog::{self as evt, *};

const TICKS: u64 = 10_000_000;
const FILE_LIMIT: u64 = 256 * 1024;
const EVENT_LIMIT: usize = 128;
const DIRECTORY_LIMIT: usize = 1024;
const REPARSE: u32 = 0x400;
const OPEN_REPARSE: u32 = 0x0020_0000;
const RECORDS: &str = "windows_processes";

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Process {
    pub exe: PathBuf,
    pub pid: u32,
    pub created: u64,
    pub exited: u64,
    pub exit_code: u32,
    /// The launcher's unique crash-channel marker filename, bound before the channel is dropped.
    #[serde(default)]
    pub marker_file: Option<String>,
}

impl Process {
    pub fn capture(exe: &Path, pid: u32, handle: HANDLE, exit_code: u32) -> Option<Self> {
        let (mut created, mut exited, mut kernel, mut user) = (
            FILETIME::default(),
            FILETIME::default(),
            FILETIME::default(),
            FILETIME::default(),
        );
        // SAFETY: the completed child's handle is still owned by Session; all outputs are locals.
        let ok = unsafe {
            windows_sys::Win32::System::Threading::GetProcessTimes(
                handle,
                &mut created,
                &mut exited,
                &mut kernel,
                &mut user,
            )
        };
        if ok == 0 {
            crate::log::line(format!(
                "windows evidence: process times unavailable: {}",
                std::io::Error::last_os_error()
            ));
            return None;
        }
        let ticks = |t: FILETIME| (u64::from(t.dwHighDateTime) << 32) | u64::from(t.dwLowDateTime);
        let record = Self {
            exe: std::fs::canonicalize(exe).ok()?,
            pid,
            created: ticks(created),
            exited: ticks(exited),
            exit_code,
            marker_file: None,
        };
        (record.pid != 0 && record.created != 0 && record.exited >= record.created)
            .then_some(record)
    }

    pub fn persist(&self, logs: &Path) -> Result<(), String> {
        let directory = logs.join(RECORDS);
        std::fs::create_dir_all(&directory).map_err(|e| e.to_string())?;
        let path = directory.join(format!("{}-{:016x}.json", self.pid, self.created));
        let text = serde_json::to_vec(self).map_err(|e| e.to_string())?;
        // One completed record per process; never overwrite an existing identity.
        use std::io::Write;
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(path)
            .and_then(|mut f| f.write_all(&text))
            .map_err(|e| e.to_string())
    }
}

fn normalized_path(path: &Path) -> String {
    let value = path.to_string_lossy().replace('/', "\\").to_lowercase();
    if let Some(unc) = value.strip_prefix("\\\\?\\unc\\") {
        format!("\\\\{unc}")
    } else {
        value.strip_prefix("\\\\?\\").unwrap_or(&value).to_string()
    }
}

fn same_path(a: &Path, b: &Path) -> bool {
    normalized_path(a) == normalized_path(b)
}

pub fn marker_time(text: &str) -> Option<u64> {
    use chrono::TimeZone;
    let naive = chrono::NaiveDateTime::parse_from_str(text, "%Y%m%dT%H%M%SZ").ok()?;
    let seconds = chrono::Utc
        .from_utc_datetime(&naive)
        .timestamp()
        .checked_add(11_644_473_600)?;
    u64::try_from(seconds).ok()?.checked_mul(TICKS)
}

/// Exact channel filename binds the marker to a process generation. Seconds-resolution marker
/// timestamps alone cannot distinguish a quickly reused PID. Unknown selected matches fail closed.
pub fn target(
    logs: Option<&Path>,
    exe: Option<&Path>,
    marker: Option<&crate::crash::Marker>,
    last: Option<&crate::launch::Finished>,
    marker_file: Option<&str>,
    selected_match: bool,
) -> Option<Process> {
    let exe = std::fs::canonicalize(exe?).ok()?;
    let Some(marker) = marker else {
        if selected_match {
            return None;
        }
        let process = last?.process.as_ref()?;
        return (same_path(&process.exe, &exe)
            && crate::launch::classify(process.exit_code).is_crash())
        .then(|| process.clone());
    };
    let marker_file = marker_file?;
    let when = marker_time(&marker.when)?;
    let matches = |p: &Process| {
        p.pid == marker.pid
            && p.marker_file.as_deref() == Some(marker_file)
            && same_path(&p.exe, &exe)
            && p.created <= when.saturating_add(TICKS)
            && when <= p.exited.saturating_add(TICKS)
            && crate::launch::classify(p.exit_code).is_crash()
    };
    if let Some(p) = last.and_then(|f| f.process.as_ref()).filter(|p| matches(p)) {
        return Some(p.clone());
    }
    let read = std::fs::read_dir(logs?.join(RECORDS)).ok()?;
    let prefix = format!("{}-", marker.pid);
    let mut selected = None;
    for entry in read.take(DIRECTORY_LIMIT).flatten() {
        if !entry.file_name().to_string_lossy().starts_with(&prefix) {
            continue;
        }
        let Ok(bytes) = read_small(&entry.path()) else {
            continue;
        };
        let Ok(p) = serde_json::from_slice::<Process>(&bytes) else {
            continue;
        };
        if matches(&p) {
            if selected.is_some() {
                return None;
            }
            selected = Some(p);
        }
    }
    selected
}

#[derive(Clone, Debug, Default, Serialize)]
pub struct Event {
    pub record: String,
    pub event_id: u32,
    pub time: u64,
    pub app_path: String,
    pub pid: u32,
    pub created: u64,
    pub report_id: String,
    pub module: String,
    pub exception_code: String,
    pub fault_offset: String,
}

impl Event {
    fn belongs(&self, p: &Process) -> bool {
        self.event_id == 1000
            && self.pid == p.pid
            && self.created == p.created
            && same_path(Path::new(&self.app_path), &p.exe)
            && self.time >= p.created
            && self.time <= p.exited.saturating_add(600 * TICKS)
    }
}

pub struct Dump {
    pub name: String,
    pub file: File,
}

#[derive(Default)]
pub struct Evidence {
    pub text: Vec<(String, String)>,
    pub dumps: Vec<Dump>,
    pub status: Vec<String>,
}

impl Evidence {
    pub fn summary(&self) -> serde_json::Value {
        serde_json::json!({"status": self.status, "observed_metadata_files": self.text.iter().map(|(n,_)| n).collect::<Vec<_>>(), "dump_candidates": self.dumps.iter().map(|d| &d.name).collect::<Vec<_>>()})
    }
}

fn id(text: &str) -> Option<String> {
    let value = text.trim().trim_matches(['{', '}']).to_ascii_lowercase();
    (value.len() == 36
        && value != "00000000-0000-0000-0000-000000000000"
        && value.bytes().enumerate().all(|(i, c)| {
            if [8, 13, 18, 23].contains(&i) {
                c == b'-'
            } else {
                c.is_ascii_hexdigit()
            }
        }))
    .then_some(value)
}

fn open_regular(path: &Path) -> Result<File, String> {
    let metadata = std::fs::symlink_metadata(path).map_err(|e| format!("file unavailable: {e}"))?;
    if !metadata.is_file() || metadata.file_attributes() & REPARSE != 0 {
        return Err("reparse/non-file refused".into());
    }
    // Keep the exact accepted object open, without write/delete sharing, through ZIP staging.
    let file = OpenOptions::new()
        .read(true)
        .share_mode(1)
        .custom_flags(OPEN_REPARSE)
        .open(path)
        .map_err(|e| format!("file unreadable: {e}"))?;
    if file
        .metadata()
        .map_err(|e| e.to_string())?
        .file_attributes()
        & REPARSE
        != 0
    {
        return Err("reparse refused".into());
    }
    Ok(file)
}

fn open_directory(path: &Path) -> Result<File, String> {
    let file = OpenOptions::new()
        .read(true)
        .share_mode(3)
        .custom_flags(OPEN_REPARSE | 0x0200_0000 /* BACKUP_SEMANTICS */)
        .open(path)
        .map_err(|e| e.to_string())?;
    let metadata = file.metadata().map_err(|e| e.to_string())?;
    if !metadata.is_dir() || metadata.file_attributes() & REPARSE != 0 {
        return Err("reparse/non-directory refused".into());
    }
    Ok(file)
}

fn read_small(path: &Path) -> Result<Vec<u8>, String> {
    let file = open_regular(path)?;
    let mut bytes = Vec::new();
    file.take(FILE_LIMIT + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 > FILE_LIMIT {
        return Err("metadata exceeds limit".into());
    }
    Ok(bytes)
}

fn decode(bytes: &[u8]) -> Result<String, String> {
    if bytes.starts_with(&[0xff, 0xfe]) || bytes.starts_with(&[0xfe, 0xff]) {
        if !bytes.len().is_multiple_of(2) {
            return Err("odd UTF-16 metadata".into());
        }
        let little = bytes[0] == 0xff;
        let words = bytes[2..].as_chunks::<2>().0.iter().map(|bytes| {
            if little {
                u16::from_le_bytes(*bytes)
            } else {
                u16::from_be_bytes(*bytes)
            }
        });
        std::char::decode_utf16(words)
            .collect::<Result<String, _>>()
            .map_err(|e| e.to_string())
    } else {
        String::from_utf8(
            bytes
                .strip_prefix(&[0xef, 0xbb, 0xbf])
                .unwrap_or(bytes)
                .to_vec(),
        )
        .map_err(|e| e.to_string())
    }
}

fn wer_matches(text: &str, p: &Process, identifiers: &BTreeSet<String>) -> Option<String> {
    let mut fields = BTreeMap::new();
    for line in text.lines() {
        if let Some((key, value)) = line.split_once('=') {
            if fields.insert(key.trim(), value.trim()).is_some() {
                return None;
            }
        }
    }
    if !same_path(Path::new(*fields.get("AppPath")?), &p.exe) {
        return None;
    }
    let timestamp: u64 = fields.get("EventTime")?.parse().ok()?;
    if timestamp < p.created || timestamp > p.exited.saturating_add(600 * TICKS) {
        return None;
    }
    ["ReportIdentifier", "IntegratorReportIdentifier"]
        .iter()
        .filter_map(|key| fields.get(key).and_then(|v| id(v)))
        .find(|key| identifiers.contains(key))
}

pub fn collect(p: Option<&Process>, memory: bool, dump_budget: u64) -> Evidence {
    let Some(p) = p else {
        return Evidence {
            status: vec!["process identity unavailable; no Windows evidence searched".into()],
            ..Default::default()
        };
    };
    let events = match query_events(p) {
        Ok(events) => events,
        Err(error) => {
            return Evidence {
                status: vec![format!("Application events unavailable: {error}")],
                ..Default::default()
            }
        }
    };
    let mut roots = Vec::new();
    for key in ["ProgramData", "LOCALAPPDATA"] {
        if let Some(base) = std::env::var_os(key) {
            for kind in ["ReportArchive", "ReportQueue"] {
                roots.push(
                    PathBuf::from(&base)
                        .join("Microsoft/Windows/WER")
                        .join(kind),
                );
            }
        }
    }
    collect_events(p, events, &roots, memory, dump_budget)
}

fn collect_events(
    p: &Process,
    events: Vec<Event>,
    roots: &[PathBuf],
    memory: bool,
    dump_budget: u64,
) -> Evidence {
    let mut evidence = Evidence::default();
    let identifiers: BTreeSet<_> = events
        .iter()
        .filter(|e| e.belongs(p))
        .filter_map(|e| id(&e.report_id))
        .collect();
    let included: Vec<_> = events
        .into_iter()
        .filter(|e| {
            e.belongs(p)
                || (e.event_id == 1001
                    && e.time >= p.created
                    && e.time <= p.exited.saturating_add(600 * TICKS)
                    && id(&e.report_id).is_some_and(|key| identifiers.contains(&key)))
        })
        .collect();
    if included.is_empty() {
        evidence.status.push("no matching event observed; Windows evidence may be disabled, inaccessible, delayed or expired".into());
    } else {
        evidence.text.push((
            "windows/application_events.json".into(),
            serde_json::to_string_pretty(&included).expect("serializable event fields"),
        ));
    }
    if identifiers.is_empty() {
        evidence
            .status
            .push("no verified report identifier; WER files not searched".into());
        return evidence;
    }
    collect_wer(p, &identifiers, roots, memory, dump_budget, &mut evidence);
    evidence
}

fn collect_wer(
    p: &Process,
    identifiers: &BTreeSet<String>,
    roots: &[PathBuf],
    memory: bool,
    mut dump_budget: u64,
    evidence: &mut Evidence,
) {
    let mut seen = BTreeSet::new();
    let mut dump_names = BTreeSet::new();
    for (root_index, root) in roots.iter().enumerate() {
        let _root_guard = match open_directory(root) {
            Ok(guard) => guard,
            Err(error) => {
                evidence
                    .status
                    .push(format!("WER store {root_index} unavailable: {error}"));
                continue;
            }
        };
        let read = match std::fs::read_dir(root) {
            Ok(read) => read,
            Err(e) => {
                evidence
                    .status
                    .push(format!("WER store {root_index} unavailable: {e}"));
                continue;
            }
        };
        for (index, entry) in read.take(DIRECTORY_LIMIT + 1).enumerate() {
            if index == DIRECTORY_LIMIT {
                evidence
                    .status
                    .push(format!("WER store {root_index} scan limit reached"));
                break;
            }
            let Ok(entry) = entry else {
                evidence
                    .status
                    .push(format!("WER store {root_index} entry unreadable"));
                continue;
            };
            let path = entry.path();
            let Ok(_folder_guard) = open_directory(&path) else {
                continue;
            };
            let text = match read_small(&path.join("Report.wer")).and_then(|b| decode(&b)) {
                Ok(text) => text,
                Err(e) => {
                    evidence
                        .status
                        .push(format!("WER store {root_index} metadata unreadable: {e}"));
                    continue;
                }
            };
            let Some(identifier) = wer_matches(&text, p, identifiers) else {
                continue;
            };
            if seen.insert(identifier.clone()) {
                evidence
                    .text
                    .push((format!("windows/wer/{identifier}/Report.wer"), text));
            }
            if !memory {
                evidence
                    .status
                    .push(format!("WER {identifier}: memory dumps not requested"));
                continue;
            }
            let Ok(files) = std::fs::read_dir(&path) else {
                evidence
                    .status
                    .push(format!("WER {identifier}: attachments unavailable"));
                continue;
            };
            for (index, file) in files.take(33).enumerate() {
                if index == 32 {
                    evidence
                        .status
                        .push(format!("WER {identifier}: attachment scan limit reached"));
                    break;
                }
                let Ok(file) = file else {
                    evidence
                        .status
                        .push(format!("WER {identifier}: attachment entry unreadable"));
                    continue;
                };
                if !file
                    .path()
                    .extension()
                    .is_some_and(|e| e.eq_ignore_ascii_case("dmp"))
                {
                    continue;
                }
                let name = format!(
                    "windows/wer/{identifier}/{}",
                    file.file_name().to_string_lossy()
                );
                if dump_names.contains(&name) {
                    continue;
                }
                match open_regular(&file.path()).and_then(|handle| {
                    handle
                        .metadata()
                        .map(|m| (handle, m.len()))
                        .map_err(|e| e.to_string())
                }) {
                    Ok((handle, size)) if size <= dump_budget => {
                        dump_budget -= size;
                        dump_names.insert(name.clone());
                        evidence.dumps.push(Dump { name, file: handle });
                    }
                    Ok(_) => evidence.status.push(format!(
                        "WER {identifier}: whole dump omitted by external-dump read budget"
                    )),
                    Err(e) => evidence
                        .status
                        .push(format!("WER {identifier}: dump unavailable: {e}")),
                }
            }
        }
    }
    if seen.is_empty() {
        evidence
            .status
            .push("no correlated WER report observed; no filename/PID-only fallback used".into());
    }
}

struct EventHandle(EVT_HANDLE);
impl Drop for EventHandle {
    fn drop(&mut self) {
        unsafe {
            EvtClose(self.0);
        }
    }
}

fn wide(value: &str) -> Vec<u16> {
    value.encode_utf16().chain(Some(0)).collect()
}
fn number(value: &str) -> Option<u64> {
    value
        .strip_prefix("0x")
        .or_else(|| value.strip_prefix("0X"))
        .map_or_else(|| value.parse().ok(), |v| u64::from_str_radix(v, 16).ok())
}

fn event_time(text: &str) -> Option<u64> {
    if let Some(value) = number(text) {
        return Some(value);
    }
    let parsed = chrono::DateTime::parse_from_rfc3339(text).ok()?;
    u64::try_from(parsed.timestamp().checked_add(11_644_473_600)?)
        .ok()?
        .checked_mul(TICKS)?
        .checked_add(u64::from(parsed.timestamp_subsec_nanos() / 100))
}

fn query_events(p: &Process) -> Result<Vec<Event>, String> {
    let seconds = p.exited / TICKS;
    let start = chrono::DateTime::from_timestamp((p.created / TICKS) as i64 - 11_644_473_600, 0)
        .ok_or("invalid creation time")?
        .to_rfc3339();
    let end = chrono::DateTime::from_timestamp(seconds as i64 - 11_644_473_600 + 601, 0)
        .ok_or("invalid exit time")?
        .to_rfc3339();
    let query = wide(&format!("*[System[((Provider[@Name='Application Error'] and EventID=1000) or (Provider[@Name='Windows Error Reporting'] and EventID=1001)) and TimeCreated[@SystemTime>='{start}' and @SystemTime<='{end}']]]"));
    let channel = wide("Application");
    // The handle and all rendered variants stay on this report worker thread.
    let result = unsafe {
        EvtQuery(
            0,
            channel.as_ptr(),
            query.as_ptr(),
            EvtQueryChannelPath | EvtQueryReverseDirection,
        )
    };
    if result == 0 {
        return Err(std::io::Error::last_os_error().to_string());
    }
    let result = EventHandle(result);
    let paths: Vec<_> = [
        "Event/System/EventRecordID",
        "Event/System/EventID",
        "Event/System/TimeCreated/@SystemTime",
        "Event/EventData/Data[@Name='AppPath']",
        "Event/EventData/Data[@Name='ProcessId']",
        "Event/EventData/Data[@Name='ProcessCreationTime']",
        "Event/EventData/Data[@Name='IntegratorReportId']",
        "Event/EventData/Data[@Name='ModuleName']",
        "Event/EventData/Data[@Name='ExceptionCode']",
        "Event/EventData/Data[@Name='FaultingOffset']",
        "Event/EventData/Data[@Name='ReportId']",
    ]
    .iter()
    .map(|p| wide(p))
    .collect();
    let pointers: Vec<_> = paths.iter().map(|p| p.as_ptr()).collect();
    let context = unsafe {
        EvtCreateRenderContext(
            pointers.len() as u32,
            pointers.as_ptr(),
            EvtRenderContextValues,
        )
    };
    if context == 0 {
        return Err(std::io::Error::last_os_error().to_string());
    }
    let context = EventHandle(context);
    let mut events = Vec::new();
    for _ in 0..EVENT_LIMIT {
        let mut event = 0;
        let mut returned = 0;
        if unsafe { EvtNext(result.0, 1, &mut event, 0, 0, &mut returned) } == 0 {
            let error = unsafe { GetLastError() };
            if error == 259 {
                return Ok(events);
            }
            return Err(format!("event enumeration error {error}"));
        }
        let event = EventHandle(event);
        let mut size = 0;
        let mut count = 0;
        unsafe {
            EvtRender(
                context.0,
                event.0,
                EvtRenderEventValues,
                0,
                std::ptr::null_mut(),
                &mut size,
                &mut count,
            );
        }
        if size == 0 || size as u64 > FILE_LIMIT {
            return Err("event rendering size refused".into());
        }
        // u64 storage aligns both EVT_VARIANT and its trailing pointer/string data.
        let mut buffer = vec![0u64; (size as usize).div_ceil(8)];
        if unsafe {
            EvtRender(
                context.0,
                event.0,
                EvtRenderEventValues,
                size,
                buffer.as_mut_ptr().cast(),
                &mut size,
                &mut count,
            )
        } == 0
        {
            return Err(std::io::Error::last_os_error().to_string());
        }
        if count as usize != paths.len()
            || (size as usize) < paths.len() * std::mem::size_of::<EVT_VARIANT>()
        {
            return Err("unexpected event property count/size".into());
        }
        let values = unsafe {
            std::slice::from_raw_parts(buffer.as_ptr().cast::<EVT_VARIANT>(), count as usize)
        };
        let value = |index| variant_text(&values[index], &buffer);
        let event_id = value(1)
            .and_then(|s| number(&s))
            .and_then(|v| u32::try_from(v).ok())
            .unwrap_or(0);
        events.push(Event {
            record: value(0).unwrap_or_default(),
            event_id,
            time: value(2).and_then(|s| event_time(&s)).unwrap_or(0),
            app_path: value(3).unwrap_or_default(),
            pid: value(4)
                .and_then(|s| number(&s))
                .and_then(|v| u32::try_from(v).ok())
                .unwrap_or(0),
            created: value(5).and_then(|s| number(&s)).unwrap_or(0),
            report_id: value(if event_id == 1001 { 10 } else { 6 }).unwrap_or_default(),
            module: value(7).unwrap_or_default(),
            exception_code: value(8).unwrap_or_default(),
            fault_offset: value(9).unwrap_or_default(),
        });
    }
    Err("event scan limit reached; collection incomplete".into())
}

fn variant_text(value: &EVT_VARIANT, buffer: &[u64]) -> Option<String> {
    // Pointee data must stay inside the successful EvtRender allocation.
    unsafe {
        Some(match value.Type as EVT_VARIANT_TYPE {
            evt::EvtVarTypeString => {
                let pointer = value.Anonymous.StringVal as usize;
                let start = buffer.as_ptr() as usize;
                let end = start + std::mem::size_of_val(buffer);
                if pointer < start || pointer >= end || !pointer.is_multiple_of(2) {
                    return None;
                }
                let words = std::slice::from_raw_parts(pointer as *const u16, (end - pointer) / 2);
                String::from_utf16(&words[..words.iter().position(|&v| v == 0)?]).ok()?
            }
            evt::EvtVarTypeGuid => {
                let pointer = value.Anonymous.GuidVal;
                let address = pointer as usize;
                let start = buffer.as_ptr() as usize;
                let end = start + std::mem::size_of_val(buffer);
                if address < start
                    || address.checked_add(std::mem::size_of::<windows_sys::core::GUID>())? > end
                {
                    return None;
                }
                let guid = pointer.read_unaligned();
                format!(
                    "{:08x}-{:04x}-{:04x}-{:02x}{:02x}-{:02x}{:02x}{:02x}{:02x}{:02x}{:02x}",
                    guid.data1,
                    guid.data2,
                    guid.data3,
                    guid.data4[0],
                    guid.data4[1],
                    guid.data4[2],
                    guid.data4[3],
                    guid.data4[4],
                    guid.data4[5],
                    guid.data4[6],
                    guid.data4[7]
                )
            }
            evt::EvtVarTypeUInt16 => value.Anonymous.UInt16Val.to_string(),
            evt::EvtVarTypeUInt32 => value.Anonymous.UInt32Val.to_string(),
            evt::EvtVarTypeUInt64 => value.Anonymous.UInt64Val.to_string(),
            evt::EvtVarTypeFileTime => value.Anonymous.FileTimeVal.to_string(),
            evt::EvtVarTypeHexInt32 => format!("0x{:08X}", value.Anonymous.UInt32Val),
            evt::EvtVarTypeHexInt64 => format!("0x{:016X}", value.Anonymous.UInt64Val),
            _ => return None,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const ID: &str = "f57f4d29-63ac-4b14-bbb5-d9424cd41112";
    fn process() -> Process {
        Process {
            exe: "C:/Games/MH/mh.exe".into(),
            pid: 42,
            created: 133000000000000000,
            exited: 133000000100000000,
            exit_code: 0xc0000409,
            marker_file: Some("mh_crash_fixture.marker".into()),
        }
    }
    fn event() -> Event {
        let p = process();
        Event {
            event_id: 1000,
            app_path: "\\\\?\\c:\\games\\mh\\MH.EXE".into(),
            pid: p.pid,
            created: p.created,
            time: p.exited,
            report_id: ID.into(),
            ..Default::default()
        }
    }
    #[test]
    fn exact_process_match_rejects_reused_pid_other_path_creation_and_late_event() {
        let p = process();
        assert!(event().belongs(&p));
        let mut e = event();
        e.pid += 1;
        assert!(!e.belongs(&p));
        let mut e = event();
        e.created += 1;
        assert!(!e.belongs(&p));
        let mut e = event();
        e.app_path = "C:/Other/mh.exe".into();
        assert!(!e.belongs(&p));
        let mut e = event();
        e.time = p.exited + 601 * TICKS;
        assert!(!e.belongs(&p));
        let mut e = event();
        e.event_id = 1001;
        assert!(!e.belongs(&p));
    }
    #[test]
    fn utf16_wer_requires_exact_correlated_identifier_path_and_time() {
        let p = process();
        let ids = BTreeSet::from([ID.to_string()]);
        let text = format!(
            "AppPath={}\r\nEventTime={}\r\nReportIdentifier={{{ID}}}\r\nSig[0].Value=Ярослав\u{1d11e}\r\n",
            p.exe.display(),
            p.exited
        );
        let bytes: Vec<_> = [0xff, 0xfe]
            .into_iter()
            .chain(text.encode_utf16().flat_map(u16::to_le_bytes))
            .collect();
        let decoded = decode(&bytes).unwrap();
        assert_eq!(wer_matches(&decoded, &p, &ids).as_deref(), Some(ID));
        assert_eq!(wer_matches(&decoded, &p, &BTreeSet::new()), None);
        assert_eq!(
            wer_matches(&decoded.replace("Games/MH", "Other"), &p, &ids),
            None
        );
        assert_eq!(
            wer_matches(&(decoded.clone() + "AppPath=C:/Other/mh.exe\n"), &p, &ids),
            None
        );
        assert!(decode(&[0xff, 0xfe, 1]).is_err());
        let big: Vec<_> = [0xfe, 0xff]
            .into_iter()
            .chain(text.encode_utf16().flat_map(u16::to_be_bytes))
            .collect();
        assert_eq!(decode(&big).unwrap(), text);
        assert_eq!(decoded, text);
        assert!(decode(&[0xff, 0xfe, 0, 0xd8]).is_err());
        assert!(decode(&[0xff]).is_err());
    }
    #[test]
    fn missing_identity_reads_no_windows_evidence() {
        let e = collect(None, true, 1024);
        assert!(e.text.is_empty());
        assert!(e.dumps.is_empty());
        assert!(e.status[0].contains("identity unavailable"));
    }
    #[test]
    fn correlated_wer_dump_requires_consent_and_keeps_exact_open_file() {
        let base = std::env::var_os("MH_TMP_WORK_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(std::env::temp_dir);
        let root = base.join(format!("wer-fixture-{}", std::process::id()));
        std::fs::create_dir_all(root.join("one")).unwrap();
        let p = process();
        let ids = BTreeSet::from([ID.to_string()]);
        std::fs::write(
            root.join("one/Report.wer"),
            format!(
                "AppPath={}\nEventTime={}\nReportIdentifier={ID}\n",
                p.exe.display(),
                p.exited
            ),
        )
        .unwrap();
        std::fs::write(root.join("one/memory.dmp"), b"selected dump bytes").unwrap();
        let mut no = Evidence::default();
        collect_wer(&p, &ids, std::slice::from_ref(&root), false, 1024, &mut no);
        assert_eq!(no.text.len(), 1);
        assert!(no.dumps.is_empty());
        let mut yes = Evidence::default();
        collect_wer(&p, &ids, std::slice::from_ref(&root), true, 1024, &mut yes);
        assert_eq!(yes.dumps.len(), 1);
        let mut content = String::new();
        (&yes.dumps[0].file).read_to_string(&mut content).unwrap();
        assert_eq!(content, "selected dump bytes");
        assert!(std::fs::write(root.join("one/memory.dmp"), b"replaced").is_err());
        drop(yes);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn linked_wer_events_only_follow_exact_crash_identity() {
        let p = process();
        let mut linked = event();
        linked.event_id = 1001;
        linked.app_path.clear();
        let mut unrelated = linked.clone();
        unrelated.report_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee".into();
        unrelated.module = "foreign-private-data".into();
        let evidence = collect_events(&p, vec![event(), linked, unrelated], &[], false, 1024);
        let rows: serde_json::Value = serde_json::from_str(&evidence.text[0].1).unwrap();
        assert_eq!(rows.as_array().unwrap().len(), 2);
        assert_eq!(rows[0]["pid"], p.pid);
        assert_eq!(rows[1]["event_id"], 1001);
        assert!(!evidence.text[0].1.contains("foreign-private-data"));
        let mut wrong = event();
        wrong.created += 1;
        let evidence = collect_events(&p, vec![wrong], &[], true, 1024);
        assert!(evidence.text.is_empty());
        assert!(evidence.dumps.is_empty());
        assert!(evidence
            .status
            .iter()
            .any(|s| s.contains("no verified report identifier")));
    }

    #[test]
    fn event_timestamps_preserve_subseconds_and_hex_identity() {
        let whole = marker_time("20261124T172802Z").unwrap();
        assert_eq!(
            event_time("2026-11-24T17:28:02.1234567Z"),
            Some(whole + 1_234_567)
        );
        assert_eq!(event_time(&whole.to_string()), Some(whole));
        assert_eq!(number("0X2A"), Some(42));
        assert_eq!(number("42"), Some(42));
        assert_eq!(id("00000000-0000-0000-0000-000000000000"), None);
    }

    fn scratch(name: &str) -> PathBuf {
        let base = std::env::var_os("MH_TMP_WORK_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(std::env::temp_dir);
        let root = base.join(format!(
            "wer-{name}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&root).unwrap();
        root
    }

    #[test]
    fn persisted_identity_supports_restart_without_attaching_latest_process_to_old_match() {
        let root = scratch("restart");
        let exe = root.join("mh.exe");
        std::fs::write(&exe, b"fixture").unwrap();
        let when = marker_time("20261124T172802Z").unwrap();
        let mut p = process();
        p.exe = std::fs::canonicalize(&exe).unwrap();
        p.created = when - 5 * TICKS;
        p.exited = when + TICKS / 4;
        p.persist(&root).unwrap();
        assert!(
            p.persist(&root).is_err(),
            "completed identities are immutable"
        );
        let marker = crate::crash::Marker {
            pid: p.pid,
            when: "20261124T172802Z".into(),
            ..Default::default()
        };
        let source = p.marker_file.as_deref();
        assert_eq!(
            target(Some(&root), Some(&exe), Some(&marker), None, source, true)
                .unwrap()
                .created,
            p.created
        );
        let mut newer = p.clone();
        // This reused PID starts within the very same coarse marker second.
        newer.created = when + TICKS / 2;
        newer.exited = when + 2 * TICKS;
        newer.marker_file = Some("mh_crash_new_generation.marker".into());
        let latest = crate::launch::Finished {
            outcome: crate::launch::classify(newer.exit_code),
            seconds: 2.0,
            process: Some(newer),
        };
        assert_eq!(
            target(
                Some(&root),
                Some(&exe),
                Some(&marker),
                Some(&latest),
                source,
                true
            )
            .unwrap()
            .created,
            p.created
        );
        assert!(target(
            Some(&root),
            Some(&exe),
            Some(&marker),
            Some(&latest),
            None,
            true
        )
        .is_none());
        assert!(target(Some(&root), Some(&exe), None, Some(&latest), None, true).is_none());
        assert_eq!(
            target(None, Some(&exe), None, Some(&latest), None, false)
                .unwrap()
                .created,
            when + TICKS / 2
        );
        let mut wrong = marker.clone();
        wrong.pid += 1;
        assert!(target(
            Some(&root),
            Some(&exe),
            Some(&wrong),
            Some(&latest),
            source,
            true
        )
        .is_none());
        let other = root.join("other.exe");
        std::fs::write(&other, b"other").unwrap();
        assert!(target(
            Some(&root),
            Some(&other),
            Some(&marker),
            Some(&latest),
            source,
            true
        )
        .is_none());
        assert!(target(None, Some(&exe), Some(&marker), None, source, true).is_none());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn locked_malformed_unlinked_and_oversize_wer_evidence_is_explicitly_omitted() {
        let root = scratch("refusals");
        let folder = root.join("one");
        std::fs::create_dir(&folder).unwrap();
        let p = process();
        let ids = BTreeSet::from([ID.to_string()]);
        let wer = folder.join("Report.wer");
        std::fs::write(
            &wer,
            format!(
                "AppPath={}\nEventTime={}\nReportIdentifier={ID}\n",
                p.exe.display(),
                p.exited
            ),
        )
        .unwrap();
        std::fs::write(folder.join("memory.dmp"), b"whole-dump").unwrap();
        let locked = OpenOptions::new()
            .read(true)
            .share_mode(0)
            .open(&wer)
            .unwrap();
        let mut evidence = Evidence::default();
        collect_wer(
            &p,
            &ids,
            std::slice::from_ref(&root),
            true,
            1024,
            &mut evidence,
        );
        assert!(evidence.text.is_empty());
        assert!(evidence.dumps.is_empty());
        assert!(evidence
            .status
            .iter()
            .any(|s| s.contains("metadata unreadable")));
        drop(locked);
        let mut evidence = Evidence::default();
        collect_wer(
            &p,
            &ids,
            std::slice::from_ref(&root),
            true,
            3,
            &mut evidence,
        );
        assert_eq!(evidence.text.len(), 1);
        assert!(evidence.dumps.is_empty());
        assert!(evidence
            .status
            .iter()
            .any(|s| s.contains("whole dump omitted")));
        std::fs::write(&wer, b"\xff").unwrap();
        let mut evidence = Evidence::default();
        collect_wer(
            &p,
            &ids,
            std::slice::from_ref(&root),
            true,
            1024,
            &mut evidence,
        );
        assert!(evidence.text.is_empty());
        assert!(evidence.dumps.is_empty());
        assert!(evidence
            .status
            .iter()
            .any(|s| s.contains("metadata unreadable")));
        std::fs::remove_dir_all(&root).unwrap();
        let mut evidence = Evidence::default();
        collect_wer(
            &p,
            &ids,
            std::slice::from_ref(&root),
            true,
            1024,
            &mut evidence,
        );
        assert!(evidence
            .status
            .iter()
            .any(|s| s.contains("store 0 unavailable")));
    }

    #[test]
    fn native_guid_and_hex_variants_preserve_windows_report_correlation() {
        let mut buffer = [0u64; 2];
        let pointer = buffer.as_mut_ptr().cast::<windows_sys::core::GUID>();
        unsafe {
            pointer.write(windows_sys::core::GUID::from_u128(
                0xf57f4d2963ac4b14bbb5d9424cd41112,
            ));
        }
        let variant = EVT_VARIANT {
            Anonymous: EVT_VARIANT_0 { GuidVal: pointer },
            Count: 0,
            Type: EvtVarTypeGuid as u32,
        };
        let rendered = variant_text(&variant, &buffer).unwrap();
        assert_eq!(rendered, ID);
        let mut crash = event();
        crash.report_id = rendered;
        let evidence = collect_events(&process(), vec![crash], &[], false, 1024);
        let rows: serde_json::Value = serde_json::from_str(&evidence.text[0].1).unwrap();
        assert_eq!(rows[0]["report_id"], ID);
        assert!(!evidence
            .status
            .iter()
            .any(|s| s.contains("no verified report identifier")));
        let invalid = EVT_VARIANT {
            Anonymous: EVT_VARIANT_0 {
                GuidVal: std::ptr::null_mut(),
            },
            ..variant
        };
        assert!(variant_text(&invalid, &buffer).is_none());
        let code = EVT_VARIANT {
            Anonymous: EVT_VARIANT_0 {
                UInt32Val: 0xc0000409,
            },
            Count: 0,
            Type: EvtVarTypeHexInt32 as u32,
        };
        assert_eq!(variant_text(&code, &buffer).as_deref(), Some("0xC0000409"));
    }
}
