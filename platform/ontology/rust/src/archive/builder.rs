//! Shared authenticated directory and FlatBuffer block writer.

use std::collections::BTreeMap;

use golc_wire::{Block, BlockArgs, Entry, EntryArgs, FlatBufferBuilder, Kind};

use super::container::{
    Content, HEADER_LEN, MAX_BLOCK, MAX_LEVEL, PAGE_SIZE, Pointer, VERSION,
    digest,
};
use super::{ArchiveError, ArchivePin};

pub(super) struct Writer {
    bytes: Vec<u8>,
    pub(super) entries: BTreeMap<String, Pointer>,
    pub(super) builder: FlatBufferBuilder<'static>,
}

impl Writer {
    pub(super) fn new() -> Self {
        Self {
            bytes: vec![0; HEADER_LEN],
            entries: BTreeMap::new(),
            builder: FlatBufferBuilder::new(),
        }
    }

    pub(super) fn len(&self) -> usize {
        self.bytes.len()
    }

    pub(super) fn add(
        &mut self,
        kind: Kind,
        key: String,
        payload: &[u8],
    ) -> Result<(), ArchiveError> {
        if payload.len() > MAX_BLOCK {
            return Err(ArchiveError::Encoding);
        }
        let key_offset = self.builder.create_string(&key);
        let payload = self.builder.create_vector(payload);
        let block = Block::create(
            &mut self.builder,
            &BlockArgs {
                kind,
                key: Some(key_offset),
                payload: Some(payload),
                ..Default::default()
            },
        );
        golc_wire::finish_block_buffer(&mut self.builder, block);
        self.index_record(key)
    }

    pub(super) fn index_record(
        &mut self,
        key: String,
    ) -> Result<(), ArchiveError> {
        let pointer = self.flush()?;
        if self.entries.insert(key, pointer).is_some() {
            return Err(ArchiveError::Encoding);
        }
        Ok(())
    }

    fn flush(&mut self) -> Result<Pointer, ArchiveError> {
        let block = self.builder.finished_data();
        if block.len() > MAX_BLOCK {
            return Err(ArchiveError::Encoding);
        }
        let pointer = Pointer {
            offset: self.bytes.len() as u64,
            length: block.len(),
            sha256: digest(block),
        };
        self.bytes.extend_from_slice(block);
        self.builder.reset();
        Ok(pointer)
    }

    fn page(
        &mut self,
        level: u8,
        chunk: &[(String, Pointer)],
    ) -> Result<Pointer, ArchiveError> {
        let mut entries = Vec::with_capacity(chunk.len());
        for (key, pointer) in chunk {
            let key = self.builder.create_string(key);
            let sha256 = self.builder.create_vector(&pointer.sha256);
            let length = pointer
                .length
                .try_into()
                .map_err(|_| ArchiveError::Encoding)?;
            entries.push(Entry::create(
                &mut self.builder,
                &EntryArgs {
                    key: Some(key),
                    offset: pointer.offset,
                    length,
                    sha256: Some(sha256),
                },
            ));
        }
        let entries = self.builder.create_vector(&entries);
        let node = Block::create(
            &mut self.builder,
            &BlockArgs {
                kind: Kind::Directory,
                level,
                entries: Some(entries),
                ..Default::default()
            },
        );
        golc_wire::finish_block_buffer(&mut self.builder, node);
        self.flush()
    }

    pub(super) fn finish(
        mut self,
        content: Content,
    ) -> Result<(Vec<u8>, ArchivePin), ArchiveError> {
        let mut entries: Vec<_> =
            std::mem::take(&mut self.entries).into_iter().collect();
        let mut level = 0;
        while entries.len() > PAGE_SIZE {
            if level == MAX_LEVEL {
                return Err(ArchiveError::Encoding);
            }
            let mut parents =
                Vec::with_capacity(entries.len().div_ceil(PAGE_SIZE));
            for chunk in entries.chunks(PAGE_SIZE) {
                let (upper, _) = chunk.last().ok_or(ArchiveError::Encoding)?;
                parents.push((upper.clone(), self.page(level, chunk)?));
            }
            entries = parents;
            level += 1;
        }
        let root = self.page(level, &entries)?;
        let all_bytes = self.bytes.len() as u64;
        let root_len =
            u32::try_from(root.length).map_err(|_| ArchiveError::Encoding)?;
        use std::io::Write;
        let header = self
            .bytes
            .get_mut(..HEADER_LEN)
            .ok_or(ArchiveError::Encoding)?;
        let mut cursor = std::io::Cursor::new(header);
        cursor.write_all(b"GOLC")?;
        cursor.write_all(&VERSION.to_le_bytes())?;
        cursor.write_all(&all_bytes.to_le_bytes())?;
        cursor.write_all(&root.offset.to_le_bytes())?;
        cursor.write_all(&root_len.to_le_bytes())?;
        cursor.write_all(&(content as u32).to_le_bytes())?;
        cursor.write_all(&root.sha256)?;
        let pin = ArchivePin(digest(cursor.into_inner()));
        Ok((self.bytes, pin))
    }
}
