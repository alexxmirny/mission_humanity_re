// Included inside crash::tests so all DbgHelp callers share the existing DUMP mutex.
// Explicit opt-in avoids making the fixture build or sensitive dump creation a default test step.
#[test]
#[ignore = "requires MH_FULL_DUMP_FIXTURE (x86 full_memory_probe.exe) and owned MH_TMP_WORK_DIR"]
fn full_memory_covers_x86_fault_heap_and_stack_without_changing_standard_capture() {
    use std::io::{BufRead, Read, Seek, SeekFrom, Write};
    use std::process::{Child, Command, Stdio};

    struct Victim(Child);
    impl Drop for Victim {
        fn drop(&mut self) {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
    fn u32_at(bytes: &[u8], offset: usize) -> u32 {
        u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap())
    }
    fn u64_at(bytes: &[u8], offset: usize) -> u64 {
        u64::from_le_bytes(bytes[offset..offset + 8].try_into().unwrap())
    }
    fn at(file: &mut std::fs::File, offset: u64, len: usize) -> Vec<u8> {
        file.seek(SeekFrom::Start(offset)).unwrap();
        let mut bytes = vec![0; len];
        file.read_exact(&mut bytes).unwrap();
        bytes
    }
    // Independent on-disk lookup of a complete virtual interval in MemoryList/Memory64List.
    // Do not search the dump for a magic string: that could pass with bytes at the wrong address.
    fn memory(path: &Path, address: u64, len: usize) -> Option<Vec<u8>> {
        let mut file = std::fs::File::open(path).unwrap();
        let header = at(&mut file, 0, 32);
        assert_eq!(u32_at(&header, 0), 0x504d_444d);
        let directory = u32_at(&header, 12) as u64;
        for i in 0..u32_at(&header, 8) {
            let entry = at(&mut file, directory + u64::from(i) * 12, 12);
            let kind = u32_at(&entry, 0);
            let rva = u32_at(&entry, 8) as u64;
            if kind == 9 {
                let head = at(&mut file, rva, 16);
                let mut data = u64_at(&head, 8);
                for n in 0..u64_at(&head, 0) {
                    let desc = at(&mut file, rva + 16 + n * 16, 16);
                    let start = u64_at(&desc, 0);
                    let size = u64_at(&desc, 8);
                    if address >= start && address + len as u64 <= start + size {
                        return Some(at(&mut file, data + address - start, len));
                    }
                    data += size;
                }
            } else if kind == 5 {
                let count = u32_at(&at(&mut file, rva, 4), 0);
                for n in 0..count {
                    let desc = at(&mut file, rva + 4 + u64::from(n) * 16, 16);
                    let start = u64_at(&desc, 0);
                    let size = u32_at(&desc, 8) as u64;
                    if address >= start && address + len as u64 <= start + size {
                        return Some(at(
                            &mut file,
                            u32_at(&desc, 12) as u64 + address - start,
                            len,
                        ));
                    }
                }
            }
        }
        None
    }

    let _serialised = DUMP.lock().unwrap_or_else(|e| e.into_inner());
    let fixture =
        PathBuf::from(std::env::var_os("MH_FULL_DUMP_FIXTURE").expect("x86 fixture path"));
    let root = PathBuf::from(std::env::var_os("MH_TMP_WORK_DIR").expect("owned scratch directory"))
        .join("x86-full-memory-regression");
    std::fs::create_dir(&root).expect("fresh, non-overwriting regression directory");
    let mut victim = Victim(
        Command::new(fixture)
            .arg(&root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start our fixture, never an arbitrary PID"),
    );
    let stdout = victim.0.stdout.take().unwrap();
    let (tx, rx) = std::sync::mpsc::channel();
    let reader = std::thread::spawn(move || {
        let mut line = String::new();
        let result = std::io::BufReader::new(stdout)
            .read_line(&mut line)
            .map(|_| line);
        let _ = tx.send(result);
    });
    let ready = rx
        .recv_timeout(std::time::Duration::from_secs(10))
        .expect("fixture must reach its held x86 access violation")
        .expect("fixture readiness");
    reader.join().unwrap();
    let fields: Vec<u64> = ready
        .split_whitespace()
        .map(|n| n.parse().unwrap())
        .collect();
    assert_eq!(fields.len(), 5);
    assert_eq!(fields[0], u64::from(victim.0.id()));
    let marker_path = root.join("probe.marker");
    let marker = Marker::read(&marker_path).unwrap();
    assert_eq!(marker.pid, victim.0.id());
    assert_eq!(u64::from(marker.tid), fields[1]);
    assert_eq!(marker.code, 0xc000_0005);
    assert!(marker.has_context);
    let standard = root.join("standard.dmp");
    let full = root.join("full.dmp");
    write_dump(&marker, &marker_path, &standard, DumpProfile::Standard).unwrap();
    write_dump(&marker, &marker_path, &full, DumpProfile::FullMemory).unwrap();
    let mut no_context = marker.clone();
    no_context.has_context = false;
    let no_context_dest = root.join("no_context_full.dmp");
    let err = write_dump(
        &no_context,
        &marker_path,
        &no_context_dest,
        DumpProfile::FullMemory,
    )
    .expect_err("full-memory diagnostics require the original x86 fault context");
    assert!(err.contains("requires the original .ctx32"), "{err}");
    assert!(!no_context_dest.exists());
    let missing_marker = root.join("missing_context.marker");
    let missing_dest = root.join("missing_context_full.dmp");
    let err = write_dump(
        &marker,
        &missing_marker,
        &missing_dest,
        DumpProfile::FullMemory,
    )
    .expect_err("a named but missing sidecar cannot yield a complete diagnostic");
    assert!(err.contains("cannot read full-memory fault context"), "{err}");
    assert!(!missing_dest.exists());
    let truncated_marker = root.join("truncated_context.marker");
    std::fs::write(Marker::ctx32_path(&truncated_marker), [0u8; 10]).unwrap();
    let truncated_dest = root.join("truncated_context_full.dmp");
    let err = write_dump(
        &marker,
        &truncated_marker,
        &truncated_dest,
        DumpProfile::FullMemory,
    )
    .expect_err("a truncated sidecar cannot yield a complete diagnostic");
    assert!(err.contains("need at least 796"), "{err}");
    assert!(!truncated_dest.exists());
    let standard_without_context = root.join("standard_without_context.dmp");
    write_dump(
        &no_context,
        &marker_path,
        &standard_without_context,
        DumpProfile::Standard,
    )
    .expect("ordinary capture remains best-effort without an x86 sidecar");
    assert!(
        minidump::Minidump::read_path(&standard_without_context)
            .unwrap()
            .get_stream::<minidump::MinidumpException>()
            .is_err(),
        "best-effort standard capture must not fabricate an exception context"
    );
    let collision = root.join("existing_full.dmp");
    let retained = b"older private capture must survive unchanged";
    std::fs::write(&collision, retained).unwrap();
    write_dump(&marker, &marker_path, &collision, DumpProfile::FullMemory)
        .expect_err("full-memory capture must refuse an existing destination");
    assert_eq!(std::fs::read(&collision).unwrap(), retained);
    victim.0.stdin.take().unwrap().write_all(b"x\n").unwrap();
    assert!(
        victim.0.wait().unwrap().success(),
        "fixture must leave its handler after acknowledgement"
    );
    // Keep the reaped Child handle alive: this PID cannot be recycled into an unrelated process.
    // A failed full capture must return failure, not claim a standard/minimal fallback succeeded.
    let dead = root.join("after_exit_full.dmp");
    write_dump(&marker, &marker_path, &dead, DumpProfile::FullMemory)
        .expect_err("an exited fixture cannot yield a full-memory snapshot");
    assert!(
        !dead.exists(),
        "a failed capture must remove its partial dump"
    );

    let heap: Vec<u8> = (0..256 * 1024)
        .map(|i| ((i * 37 + 11) % 251) as u8)
        .collect();
    let stack: Vec<u8> = (0..4096).map(|i| ((i * 19 + 7) % 253) as u8).collect();
    assert_eq!(
        memory(&full, fields[2], heap.len()).as_deref(),
        Some(heap.as_slice())
    );
    assert_eq!(
        memory(&full, fields[3], stack.len()).as_deref(),
        Some(stack.as_slice())
    );
    assert!(
        memory(&standard, fields[2], heap.len()).is_none(),
        "ordinary reports must not silently become whole-heap captures"
    );
    for (path, is_full) in [(&standard, false), (&full, true)] {
        let mut file = std::fs::File::open(path).unwrap();
        let flags = u64_at(&at(&mut file, 0, 32), 24);
        if !is_full {
            assert_eq!(flags & 0x121, 0x121, "requested standard capture flags");
        }
        assert_eq!(
            flags & 2 != 0,
            is_full,
            "full memory only in the opt-in capture"
        );
        // WithFullMemory can replace the redundant DataSegs/ThreadData bits; DbgHelp can
        // also add flags. Verify full-memory content above, not an exact policy echo.
        let dump = minidump::Minidump::read_path(path).unwrap();
        let exception = dump.get_stream::<minidump::MinidumpException>().unwrap();
        assert_eq!(exception.get_crashing_thread_id(), marker.tid);
        assert_eq!(exception.raw.exception_record.exception_code, 0xc000_0005);
        assert_eq!(exception.raw.exception_record.exception_address, fields[4]);
        let location = &exception.raw.thread_context;
        assert_eq!(
            location.data_size, 716,
            "actual x86 context, not an x64 fixture"
        );
        let bytes = at(
            &mut file,
            u64::from(location.rva),
            location.data_size as usize,
        );
        let context: WOW64_CONTEXT = unsafe { std::ptr::read_unaligned(bytes.as_ptr().cast()) };
        assert_eq!(u64::from(context.Eip), fields[4]);
        assert!(context.Esp != 0);
        if is_full {
            assert!(
                memory(path, u64::from(context.Esp), 256).is_some(),
                "the original x86 fault stack must be covered at its recorded ESP"
            );
        }
        dump.get_stream::<minidump::MinidumpThreadList>().unwrap();
        dump.get_stream::<minidump::MinidumpModuleList>().unwrap();
    }
    // Raw dumps deliberately remain under the owned run for the caller's explicit disposition.
}
