import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Privacy Policy",
  description:
    "Privacy Policy for SecureAI Verify and the design-partner waitlist on verify.secureai.dev.",
};

export default function PrivacyPage() {
  return (
    <main className="prose">
      <p className="kicker">Legal</p>
      <h1>Privacy Policy</h1>
      <p className="lede">
        Last updated December 22, 2026 · Covers the SecureAI Verify application and the
        design-partner waitlist on verify.secureai.dev, operated by SecureAI LLC.
      </p>

      <h2>1. Design-partner waitlist form</h2>
      <p>When you submit the waitlist form on verify.secureai.dev, we collect:</p>
      <ul>
        <li>
          what you type in: your name, work email, company and role, roughly how many vendors you
          pay and how, and (if you fill it in) how you verify bank-detail changes today;
        </li>
        <li>the date and time you submitted the form; and</li>
        <li>
          a one-way scrambled (hashed) version of your network address, used only to limit spam and
          repeated submissions (we do not store the raw IP address for waitlist entries).
        </li>
      </ul>
      <p>
        We use waitlist information only to contact you about SecureAI Verify. Waitlist submissions
        are stored with our hosting provider, Cloudflare. To have your waitlist entry deleted, email{" "}
        <a href="mailto:hello@secureai.dev">hello@secureai.dev</a> from the address you signed up
        with.
      </p>

      <h2>2. SecureAI Verify application</h2>
      <p>
        When you use the SecureAI Verify app (/verify, /billing, /enroll/*, /v/*, /sign-in,
        /sign-up), we collect and process the following categories of information:
      </p>
      <ul>
        <li>
          <strong>Workspace accounts (Clerk):</strong> Account and authentication records managed by
          Clerk, such as your name, email address, user identifier, and sign-in sessions, along with
          your workspace name, membership, and verification procedure text.
        </li>
        <li>
          <strong>Enrolled Approvers:</strong> Display name, email address, optional phone number,
          contact source selected by the workspace, who added the contact, and enrollment status and
          timestamps.
        </li>
        <li>
          <strong>Passkeys (WebAuthn):</strong> Credential ID, public key, signature counter,
          authenticator identifier (AAGUID), transports, and WebAuthn assertion metadata recorded in
          approval receipts. The passkey&apos;s private key stays on the Approver&apos;s device and
          is never sent to SecureAI.
        </li>
        <li>
          <strong>Approval requests and receipts:</strong> Vendor/payee details, amounts, request
          parameters, requester and Approver records, timestamps, and signed receipt hashes (JSON
          and PDF). When a destination bank account number is entered, the Service is designed to
          store only the last four digits plus a keyed hash (HMAC), not the raw full account number.
        </li>
        <li>
          <strong>Subscription billing (Stripe):</strong> Plan tier, subscription status, and Stripe
          customer/subscription identifiers. Payment card numbers and billing details are collected
          and processed directly by Stripe and are not stored on SecureAI servers.
        </li>
      </ul>

      <h2>3. How we use information</h2>
      <p>We use this information solely to:</p>
      <ul>
        <li>
          provide, operate, and secure SecureAI Verify, including sending enrollment and approval
          links and generating signed receipts;
        </li>
        <li>
          enforce authentication, self-approval checks, usage limits, and anti-abuse rate limits;
        </li>
        <li>process subscriptions and billing through Stripe; and</li>
        <li>respond to support, privacy, and waitlist inquiries.</li>
      </ul>
      <p>
        We do not sell or rent personal information, and we do not share it with third parties for
        advertising or cross-context behavioral marketing.
      </p>

      <h2>4. Service providers</h2>
      <p>
        We rely on third-party infrastructure and service providers to operate SecureAI Verify:
      </p>
      <ul>
        <li>
          <strong>Cloudflare:</strong> Website hosting, request routing, and waitlist storage.
        </li>
        <li>
          <strong>Railway:</strong> Application hosting and PostgreSQL database storage.
        </li>
        <li>
          <strong>Clerk:</strong> User authentication and session management.
        </li>
        <li>
          <strong>Stripe:</strong> Subscription checkout, payment processing, and customer billing
          portal.
        </li>
        <li>
          <strong>Google (Gmail):</strong> Sending transactional enrollment and approval emails.
        </li>
        <li>
          <strong>Slack:</strong> Optional workspace approval-request integration when configured by
          a customer.
        </li>
      </ul>

      <h2>5. Cookies and tracking</h2>
      <p>
        The marketing and waitlist pages on verify.secureai.dev use no analytics, advertising
        trackers, or cookies. The Verify web application uses strictly necessary authentication and
        session cookies (via Clerk) to keep signed-in workspace users logged in.
      </p>

      <h2>6. Your choices, access, and deletion</h2>
      <ul>
        <li>
          You may request access to, correction of, or deletion of personal information we hold
          about you by emailing <a href="mailto:hello@secureai.dev">hello@secureai.dev</a>.
        </li>
        <li>
          Workspace owners and admins can revoke an enrolled Approver inside the app, which cancels
          that Approver&apos;s pending requests.
        </li>
        <li>
          If you are an Approver enrolled by one of our business customers, we may coordinate with
          or refer your request to that customer workspace.
        </li>
      </ul>

      <h2>7. Business use; not for children</h2>
      <p>
        SecureAI Verify is intended for business use and is not directed to children. We do not
        knowingly collect personal information from children. If you believe a child has provided
        personal information to us, contact{" "}
        <a href="mailto:hello@secureai.dev">hello@secureai.dev</a> so we can delete it.
      </p>

      <h2>8. Changes and contact</h2>
      <p>
        We may update this Privacy Policy by posting a revised version at{" "}
        <a href="https://verify.secureai.dev/privacy">https://verify.secureai.dev/privacy</a> with
        an updated date. Questions or privacy requests:{" "}
        <a href="mailto:hello@secureai.dev">hello@secureai.dev</a> · SecureAI LLC.
      </p>
      <p>
        See also the <Link href="/terms">Terms of Service</Link>.
      </p>
    </main>
  );
}
