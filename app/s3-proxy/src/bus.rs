//! PostgreSQL's `LISTEN`/`NOTIFY` (D79, D84): one listening connection, with reconnects, as
//! `app/api/src/core/bus.py` has it.
//!
//! What the proxy derives from notifications (its directory) is only correct while it hears
//! every one of them. So whenever the listening connection is made or lost, the directory drops
//! everything, and `listening` says whether to cache at all: while it is false, nothing is.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use futures_util::StreamExt;
use futures_util::stream::poll_fn;
use tokio::sync::{Notify, mpsc};
use tokio_postgres::{AsyncMessage, NoTls};

use crate::directory::Directory;

/// Seconds between reconnect attempts, and between checks that an idle connection is alive
/// (a dead network may never close the socket).
const RETRY: Duration = Duration::from_secs(1);
const KEEPALIVE: Duration = Duration::from_secs(10);

pub const CHANNELS: [&str; 2] = [crate::directory::CHANNEL, crate::directory::UPLOADS_CHANNEL];

pub struct Bus {
    dsn: String,
    pub listening: Arc<AtomicBool>,
    directory: Arc<Directory>,
    /// Every notification received, for tests (`FLOCK_S3_TEST_HOOKS`).
    pub log: Option<parking_lot::Mutex<Vec<(String, String)>>>,
}

impl Bus {
    pub fn new(dsn: String, directory: Arc<Directory>, keep_log: bool) -> Arc<Self> {
        Arc::new(Self {
            dsn,
            listening: directory.listening.clone(),
            directory,
            log: keep_log.then(|| parking_lot::Mutex::new(Vec::new())),
        })
    }

    fn reset(&self) {
        self.directory.invalidate();
    }

    fn dispatch(&self, channel: &str, payload: &str) {
        match channel {
            crate::directory::CHANNEL => self.directory.invalidate(),
            crate::directory::UPLOADS_CHANNEL => self.directory.forget_upload(payload),
            _ => {}
        }
        if let Some(log) = &self.log {
            log.lock().push((channel.to_owned(), payload.to_owned()));
        }
    }

    /// Start listening; returns once the first connection listens (or failed to, or 10 seconds
    /// passed).
    pub async fn start(self: &Arc<Self>) -> tokio::task::JoinHandle<()> {
        let connected = Arc::new(Notify::new());
        let bus = self.clone();
        let first = connected.clone();
        let task = tokio::spawn(async move { bus.run(first).await });
        let _ = tokio::time::timeout(Duration::from_secs(10), connected.notified()).await;
        task
    }

    async fn run(self: Arc<Self>, connected: Arc<Notify>) {
        loop {
            if let Err(e) = self.listen_once(&connected).await {
                tracing::error!("listening on {} failed; retrying: {e}", CHANNELS.join(", "));
                connected.notify_one();
            }
            if self.listening.swap(false, Ordering::SeqCst) {
                self.reset();
            }
            tokio::time::sleep(RETRY).await;
        }
    }

    async fn listen_once(&self, connected: &Notify) -> anyhow::Result<()> {
        let (client, mut connection) = tokio_postgres::connect(&self.dsn, NoTls).await?;
        let (tx, mut rx) = mpsc::unbounded_channel();
        // The connection only makes progress while polled: forward its notifications, and end
        // when it closes.
        let driver = tokio::spawn(async move {
            let mut messages = poll_fn(move |cx| connection.poll_message(cx));
            while let Some(message) = messages.next().await {
                match message {
                    Ok(AsyncMessage::Notification(n)) => {
                        if tx.send((n.channel().to_owned(), n.payload().to_owned())).is_err() {
                            break;
                        }
                    }
                    Ok(_) => {}
                    Err(e) => {
                        tracing::warn!("listening connection failed: {e}");
                        break;
                    }
                }
            }
        });
        let result = async {
            let listens: String = CHANNELS.iter().map(|c| format!("LISTEN \"{c}\";")).collect();
            client.batch_execute(&listens).await?;
            self.listening.store(true, Ordering::SeqCst);
            self.reset(); // anything derived before now may have missed a notification
            connected.notify_one();
            let mut keepalive = tokio::time::interval(KEEPALIVE);
            keepalive.tick().await;
            loop {
                tokio::select! {
                    message = rx.recv() => match message {
                        Some((channel, payload)) => self.dispatch(&channel, &payload),
                        None => anyhow::bail!("the listening connection closed"),
                    },
                    _ = keepalive.tick() => {
                        tokio::time::timeout(KEEPALIVE, client.simple_query("SELECT 1")).await??;
                    }
                }
            }
        }
        .await;
        driver.abort();
        result
    }
}
