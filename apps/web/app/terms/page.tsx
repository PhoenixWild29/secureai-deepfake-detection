import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Terms of Service",
  description:
    "Terms of Service for SecureAI Verify: passkey approvals for payment and vendor bank-detail changes.",
};

export default function TermsPage() {
  return (
    <main className="prose">
      <p className="kicker">Legal</p>
      <h1>SecureAI Verify Terms of Service</h1>
      <p className="lede">
        Effective December 22, 2026 · Provided by SecureAI LLC · Contact:{" "}
        <a href="mailto:hello@secureai.dev">hello@secureai.dev</a>
      </p>
      <p>
        Plain-language summary: SecureAI Verify helps businesses record out-of-band passkey
        confirmations for payment and vendor bank-change requests. SecureAI does not move money,
        does not verify bank-account ownership, and does not guarantee that any payment or
        bank-detail change is legitimate.
      </p>

      <h2>1. Scope and acceptance</h2>
      <p>
        These Terms of Service (&quot;Terms&quot;) govern your access to and use of SecureAI
        Verify—including the web application, enrollment and approval pages, API, and related
        services offered at verify.secureai.dev (collectively, the &quot;Service&quot;)—provided by
        SecureAI LLC (&quot;SecureAI&quot;, &quot;we&quot;, &quot;us&quot;). These Terms apply only
        to SecureAI Verify. Creating an account requires checking the box agreeing to these Terms
        and the Privacy Policy. By creating an account (after checking that box), subscribing to a
        plan, or using the Service, you agree to these Terms on behalf of yourself and the business
        or organization you represent (&quot;Customer&quot; or &quot;you&quot;). If you sign a
        separate written agreement with SecureAI LLC for the Service, that written agreement
        controls to the extent of any conflict.
      </p>

      <h2>2. What SecureAI Verify does</h2>
      <p>SecureAI Verify allows authorized workspace users to:</p>
      <ul>
        <li>
          enroll designated vendor or payment contacts (&quot;Approvers&quot;) who register a device
          passkey (WebAuthn);
        </li>
        <li>
          create approval requests for payments, wire/ACH instructions, or vendor bank-detail
          changes and send one-time approval links;
        </li>
        <li>
          record an Approver&apos;s passkey-confirmed approval, denial, or fraud report tied to the
          exact request details; and
        </li>
        <li>generate signed JSON and PDF evidence receipts on eligible plans.</li>
      </ul>
      <p>
        The Service enforces a self-approval check designed to prevent a requester from approving
        their own request.
      </p>

      <h2>3. Important limitations and no guarantee</h2>
      <ul>
        <li>
          <strong>No payment processing or fraud guarantee:</strong> SecureAI does not initiate,
          hold, or move funds, and does not guarantee that any payment, invoice, vendor, or
          bank-detail change is legitimate. You remain solely responsible for your payment controls
          and decisions to release funds.
        </li>
        <li>
          <strong>No insurer, auditor, or court confirmation:</strong> SecureAI has not confirmed
          that any insurer, broker, auditor, regulator, or court will accept a SecureAI Verify
          receipt as satisfying a policy condition, callback requirement, or evidentiary standard.
          Confirm your requirements with your own broker, insurer, auditor, or legal counsel.
        </li>
        <li>
          <strong>Unavailable features not promised:</strong> Features not enabled in
          production—such as automated phone callbacks, SMS delivery, or bank-account ownership
          verification—are not promised as part of the Service.
        </li>
      </ul>

      <h2>4. Accounts, workspaces, and Approvers</h2>
      <ul>
        <li>
          <strong>Workspace accounts:</strong> Workspace users sign in through our authentication
          provider, Clerk. You are responsible for keeping your credentials secure and for all
          activity under your account or workspace.
        </li>
        <li>
          <strong>Approver authority and accuracy:</strong> You are responsible for the accuracy of
          request details you enter and for having the right and authority to submit Approver
          contact details (names, email addresses, and optional phone numbers) and send them
          enrollment or approval links.
        </li>
        <li>
          <strong>Approvers:</strong> Enrolled Approvers confirm, deny, or report fraud using their
          device passkey and do not need a workspace account. Approver personal information is
          handled under our <Link href="/privacy">Privacy Policy</Link>.
        </li>
      </ul>

      <h2>5. Subscriptions, billing, and cancellation</h2>
      <ul>
        <li>
          <strong>Plans:</strong> SecureAI Verify offers a free tier and paid recurring monthly
          subscriptions (including personal Pro and workspace Team plans) as shown in the in-app
          billing screen and Stripe checkout. Paid plans unlock signed evidence receipts and higher
          monthly usage and seat limits.
        </li>
        <li>
          <strong>Billing via Stripe:</strong> Paid subscriptions are billed monthly in advance
          through Stripe and renew automatically until canceled. By starting a paid subscription,
          you authorize Stripe to charge your chosen payment method on a recurring basis.
        </li>
        <li>
          <strong>Managing or canceling:</strong> You can update your payment method, view invoices,
          or cancel your subscription at any time using the &quot;Manage billing&quot; portal in the
          app. Cancellation stops future renewals; access continues through the end of the current
          paid billing period unless otherwise required by law.
        </li>
      </ul>

      <h2>6. Acceptable use and data restrictions</h2>
      <p>The Service is for business use only. You agree not to:</p>
      <ul>
        <li>use the Service for unlawful, fraudulent, or unauthorized purposes;</li>
        <li>
          attempt to bypass authentication, self-approval checks, rate limits, or subscription
          gates;
        </li>
        <li>probe, disrupt, or reverse-engineer the Service; or</li>
        <li>
          submit protected health information regulated by HIPAA, payment cardholder data regulated
          by PCI-DSS, or other highly regulated personal data beyond the business payment and vendor
          contact details the Service is designed to record.
        </li>
      </ul>
      <p>
        When a verification request includes a destination bank account number, the Service is
        designed to store only the last four digits and a keyed cryptographic hash (HMAC), rather
        than the raw full account number.
      </p>

      <h2>7. Privacy and customer data</h2>
      <p>
        Our collection and use of information is described in the{" "}
        <Link href="/privacy">SecureAI Verify Privacy Policy</Link>. You retain ownership of the
        business records and request data you submit to the Service, and you grant SecureAI the
        limited right to host, process, and transmit that data as needed to operate, secure, and
        support the Service.
      </p>

      <h2>8. Disclaimer of warranties and limitation of liability</h2>
      <p>
        THE SERVICE IS PROVIDED &quot;AS IS&quot; AND &quot;AS AVAILABLE,&quot; WITHOUT WARRANTIES
        OF ANY KIND, WHETHER EXPRESS, IMPLIED, OR STATUTORY, INCLUDING IMPLIED WARRANTIES OF
        MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, OR NON-INFRINGEMENT. WE DO NOT WARRANT
        THAT THE SERVICE WILL BE UNINTERRUPTED, ERROR-FREE, OR FREE OF SECURITY INCIDENTS, AND WE
        MAKE NO UPTIME OR SERVICE-LEVEL COMMITMENT.
      </p>
      <p>
        TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, SECUREAI LLC AND ITS AFFILIATES WILL NOT
        BE LIABLE FOR ANY INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, EXEMPLARY, OR PUNITIVE
        DAMAGES, OR FOR ANY LOST PROFITS, LOST DATA, BUSINESS INTERRUPTION, OR FRAUDULENT OR
        UNAUTHORIZED PAYMENTS OR FUNDS TRANSFERS, ARISING OUT OF OR RELATING TO THESE TERMS OR THE
        SERVICE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGES.
      </p>

      <h2>9. Suspension, termination, and export</h2>
      <p>
        You may stop using the Service at any time and cancel any paid subscription through the
        billing portal. We may suspend or terminate access if you materially breach these Terms,
        create a security or legal risk, or if we discontinue the Service. Before closing your
        account, you should download any JSON or PDF receipts you wish to keep for your records.
      </p>

      <h2>10. Changes and contact</h2>
      <p>
        We may update these Terms from time to time by posting the revised version at{" "}
        <a href="https://verify.secureai.dev/terms">https://verify.secureai.dev/terms</a> with an
        updated effective date. Continued use of the Service after changes take effect constitutes
        acceptance of the updated Terms.
      </p>
      <p>
        Questions about these Terms? Email{" "}
        <a href="mailto:hello@secureai.dev">hello@secureai.dev</a>.
      </p>
    </main>
  );
}
