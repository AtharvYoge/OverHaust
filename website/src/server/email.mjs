import net from "node:net";
import tls from "node:tls";
import { log } from "./logger.mjs";

let sender = null;

export function setMailerForTests(fn) {
  sender = fn;
}

function readReply(socket) {
  return new Promise((resolve, reject) => {
    let data = "";
    const onData = (chunk) => {
      data += chunk.toString("utf8");
      const lines = data.split(/\r?\n/).filter(Boolean);
      const last = lines[lines.length - 1] || "";
      if (/^\d{3} /.test(last)) {
        cleanup();
        const code = Number(last.slice(0, 3));
        if (code >= 400) reject(Object.assign(new Error("smtp_rejected"), { code: "smtp" }));
        else resolve(code);
      }
    };
    const onError = (error) => {
      cleanup();
      reject(error);
    };
    const cleanup = () => {
      socket.off("data", onData);
      socket.off("error", onError);
    };
    socket.on("data", onData);
    socket.on("error", onError);
  });
}

function sendLine(socket, line) {
  socket.write(`${line}\r\n`);
  return readReply(socket);
}

function connect(host, port) {
  return new Promise((resolve, reject) => {
    const socket =
      port === 465
        ? tls.connect({ host, port, servername: host })
        : net.connect({ host, port });
    const fail = (error) => {
      socket.destroy();
      reject(error);
    };
    socket.once("error", fail);
    socket.once(port === 465 ? "secureConnect" : "connect", () => {
      socket.off("error", fail);
      resolve(socket);
    });
  });
}

async function smtpSend({ to, subject, text }) {
  const host = process.env.SMTP_HOST.trim();
  const port = Number(process.env.SMTP_PORT || 587);
  const from = process.env.SMTP_FROM.trim();
  const user = (process.env.SMTP_USER || "").trim();
  const pass = process.env.SMTP_PASSWORD || "";
  const socket = await connect(host, port);
  try {
    await readReply(socket);
    await sendLine(socket, "EHLO overhaust.local");
    if (port !== 465) {
      await sendLine(socket, "STARTTLS");
      const secure = await new Promise((resolve, reject) => {
        const next = tls.connect({ socket, servername: host }, () => resolve(next));
        socket.once("error", reject);
      });
      await sendLine(secure, "EHLO overhaust.local");
      await authAndSend(secure, { user, pass, from, to, subject, text });
      secure.end();
      return;
    }
    await authAndSend(socket, { user, pass, from, to, subject, text });
    socket.end();
  } catch (error) {
    socket.destroy();
    throw error;
  }
}

async function authAndSend(socket, { user, pass, from, to, subject, text }) {
  if (user) {
    await sendLine(socket, "AUTH LOGIN");
    await sendLine(socket, Buffer.from(user).toString("base64"));
    await sendLine(socket, Buffer.from(pass).toString("base64"));
  }
  await sendLine(socket, `MAIL FROM:<${from}>`);
  await sendLine(socket, `RCPT TO:<${to}>`);
  await sendLine(socket, "DATA");
  const body = `From: ${from}\r\nTo: ${to}\r\nSubject: ${subject}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n${text}\r\n.`;
  socket.write(`${body}\r\n`);
  await readReply(socket);
  await sendLine(socket, "QUIT");
}

export async function deliverMail(mail) {
  if (sender) return sender(mail);
  if (!process.env.SMTP_HOST?.trim() || !process.env.SMTP_FROM?.trim()) return "not_configured";
  try {
    await smtpSend(mail);
    log("email_sent");
    return "sent";
  } catch {
    log("email_send_failed");
    return "failed";
  }
}
