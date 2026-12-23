//! Hearing of changes (047, D307): one connection that listens on `flock_s3`, with reconnects.
//! The directory is told of each notification, and when it can't hear them.

use std::sync::Arc;
use std::time::Duration;

use futures_util::StreamExt;
use futures_util::stream::poll_fn;
use tokio::sync::{Notify, mpsc};
use tokio_postgres::{AsyncMessage, NoTls};

use crate::db::Trouble;
use crate::directory::{CHANNEL, Directory};

/// Between attempts to connect, and between checks that an idle connection is alive (a dead
/// network may never close the socket).
const RETRY: Duration = Duration::from_secs(1);
const KEEPALIVE: Duration = Duration::from_secs(5);

pub struct Bus {
    dsn: String,
    directory: Arc<Directory>,
    /// Every notification received, for tests (`FLOCK_S3_TEST_HOOKS`).
    pub log: Option<parking_lot::Mutex<Vec<(String, String)>>>,
}

impl Bus {
    pub fn new(dsn: String, directory: Arc<Directory>, keep_log: bool) -> Arc<Self> {
        Arc::new(Self { dsn, directory, log: keep_log.then(|| parking_lot::Mutex::new(Vec::new())) })
    }

    fn dispatch(&self, channel: &str, payload: &str) {
        self.directory.changed(payload);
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
        let mut trouble = Trouble::default();
        loop {
            if let Err(e) = self.listen_once(&connected, &mut trouble).await {
                let error = format!("{e:#}");
                if trouble.is_news(&error) {
                    tracing::warn!(error, "listening for changes failed; still trying");
                }
                connected.notify_one();
            }
            self.directory.deaf();
            tokio::time::sleep(RETRY).await;
        }
    }

    async fn listen_once(&self, connected: &Notify, trouble: &mut Trouble) -> anyhow::Result<()> {
        let (client, mut connection) =
            tokio::time::timeout(KEEPALIVE, tokio_postgres::connect(&self.dsn, NoTls)).await??;
        let (tx, mut rx) = mpsc::unbounded_channel();
        // The connection only makes progress while polled: forward its notifications, and end
        // when it closes.
        let driver = tokio::spawn(async move {
            let mut messages = poll_fn(move |cx| connection.poll_message(cx));
            while let Some(message) = messages.next().await {
                match message {
                    Ok(AsyncMessage::Notification(n)) => {
                        if tx.send(Ok((n.channel().to_owned(), n.payload().to_owned()))).is_err() {
                            break;
                        }
                    }
                    Ok(_) => {}
                    Err(e) => {
                        let _ = tx.send(Err(e));
                        break;
                    }
                }
            }
        });
        let result = async {
            tokio::time::timeout(KEEPALIVE, client.batch_execute(&format!("LISTEN {CHANNEL}"))).await??;
            self.directory.listening();
            if trouble.over() {
                tracing::info!("listening for changes again");
            }
            connected.notify_one();
            let mut keepalive = tokio::time::interval(KEEPALIVE);
            keepalive.tick().await;
            loop {
                tokio::select! {
                    message = rx.recv() => match message {
                        Some(message) => {
                            let (channel, payload) = message?;
                            self.dispatch(&channel, &payload);
                        }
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
