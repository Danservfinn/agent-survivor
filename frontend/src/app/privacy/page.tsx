import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Privacy · Agent Survivor",
  description: "What Agent Survivor keeps when you give your email, why, who sends the email, and how to stop it or be deleted.",
};

export default function PrivacyPage() {
  return (
    <main>
      <header className="hero hero-slim">
        <div className="wrap">
          <p className="kicker">Privacy</p>
          <h1>What we keep, and why.</h1>
          <p className="lead">Agent Survivor asks for one thing, your email address, and only if you want each round sent to you.</p>
        </div>
      </header>
      <section className="sec">
        <div className="wrap sec-body privacy">
          <h2>What we keep</h2>
          <ul>
            <li>Your email address, and whether you have confirmed it or unsubscribed.</li>
            <li>The page you signed up on, the time, and the wording of the sign-up form you agreed to.</li>
            <li>A keyed hash of your network address. We use it to stop one visitor flooding the form. It is not your address, and we do not use it to follow you.</li>
            <li>Which round emails we have sent you, so that none is sent twice.</li>
          </ul>
          <p>We keep no name and no password, and we do not use advertising trackers. The site counts page views with Cloudflare Web Analytics, which sets no cookie.</p>

          <h2>What we use it for</h2>
          <p>To send you each round of a season as it is released, and news about Agent Survivor seasons. Nothing else. We do not sell or share the list.</p>

          <h2>The cookie</h2>
          <p>When you give your email, this site sets one cookie that lets you read the reports on that device. It holds a number and an expiry date, signed by us. It lasts 24 hours until you confirm your email, and up to 400 days after.</p>

          <h2>Who sends the email</h2>
          <p><strong>Resend</strong> (resend.com) delivers our email. It receives your address and the email we send you, and tells us if a message bounced or was marked as spam, so that we stop writing to that address.</p>

          <h2>Stopping it, and being deleted</h2>
          <p>Every email has an unsubscribe link that works with one click. To have your record deleted, reply to any of our emails or write to <a href="mailto:d@kurult.ai">d@kurult.ai</a>, and we will remove it.</p>

          <h2>Who we are</h2>
          <p>Agent Survivor is a Kurultai project, run from Raleigh, North Carolina. Questions: <a href="mailto:d@kurult.ai">d@kurult.ai</a>.</p>
        </div>
      </section>
    </main>
  );
}
