import assert from "node:assert/strict";
import test from "node:test";

import {
  LEGAL_ACCEPTANCE_METADATA_KEY,
  LEGAL_EFFECTIVE_DATE,
  LEGAL_PRIVACY_PATH,
  LEGAL_TERMS_PATH,
  buildLegalAcceptanceRecord,
  buildLegalAcceptanceUnsafeMetadata,
  isSignUpContinuationPath,
  mergeLegalAcceptanceUserId,
  needsLegalAcceptanceUserIdStamp,
  parsePendingLegalAcceptance,
  readLegalAcceptance,
} from "./legal-acceptance.ts";

test("buildLegalAcceptanceRecord uses December 22, 2026 effective dates", () => {
  const record = buildLegalAcceptanceRecord("2026-12-22T18:00:00.000Z");
  assert.equal(record.termsEffectiveDate, LEGAL_EFFECTIVE_DATE);
  assert.equal(record.privacyEffectiveDate, "2026-12-22");
  assert.equal(record.termsPath, LEGAL_TERMS_PATH);
  assert.equal(record.privacyPath, LEGAL_PRIVACY_PATH);
  assert.equal(record.acceptedAt, "2026-12-22T18:00:00.000Z");
  assert.equal(record.userId, undefined);
});

test("buildLegalAcceptanceUnsafeMetadata nests under legalAcceptance", () => {
  const metadata = buildLegalAcceptanceUnsafeMetadata("2026-12-22T18:00:00.000Z", "user_abc");
  assert.deepEqual(metadata[LEGAL_ACCEPTANCE_METADATA_KEY], {
    acceptedAt: "2026-12-22T18:00:00.000Z",
    termsEffectiveDate: "2026-12-22",
    privacyEffectiveDate: "2026-12-22",
    termsPath: "/terms",
    privacyPath: "/privacy",
    userId: "user_abc",
  });
});

test("readLegalAcceptance rejects incomplete metadata", () => {
  assert.equal(readLegalAcceptance(null), null);
  assert.equal(readLegalAcceptance({}), null);
  assert.equal(
    readLegalAcceptance({
      legalAcceptance: { acceptedAt: "2026-12-22T18:00:00.000Z" },
    }),
    null,
  );
});

test("needsLegalAcceptanceUserIdStamp is true until userId matches", () => {
  const metadata = buildLegalAcceptanceUnsafeMetadata("2026-12-22T18:00:00.000Z");
  assert.equal(needsLegalAcceptanceUserIdStamp(metadata, "user_1"), true);
  assert.equal(
    needsLegalAcceptanceUserIdStamp(
      buildLegalAcceptanceUnsafeMetadata("2026-12-22T18:00:00.000Z", "user_1"),
      "user_1",
    ),
    false,
  );
  assert.equal(needsLegalAcceptanceUserIdStamp({}, "user_1"), false);
});

test("mergeLegalAcceptanceUserId stamps userId without dropping other keys", () => {
  const merged = mergeLegalAcceptanceUserId(
    {
      referral: "partner",
      ...buildLegalAcceptanceUnsafeMetadata("2026-12-22T18:00:00.000Z"),
    },
    "user_xyz",
  );
  assert.ok(merged);
  assert.equal(merged.referral, "partner");
  assert.deepEqual(merged[LEGAL_ACCEPTANCE_METADATA_KEY], {
    acceptedAt: "2026-12-22T18:00:00.000Z",
    termsEffectiveDate: "2026-12-22",
    privacyEffectiveDate: "2026-12-22",
    termsPath: "/terms",
    privacyPath: "/privacy",
    userId: "user_xyz",
  });
  assert.equal(
    mergeLegalAcceptanceUserId(
      buildLegalAcceptanceUnsafeMetadata("2026-12-22T18:00:00.000Z", "user_xyz"),
      "user_xyz",
    ),
    null,
  );
});

test("parsePendingLegalAcceptance restores a stored acceptedAt", () => {
  assert.equal(parsePendingLegalAcceptance(null), null);
  assert.equal(parsePendingLegalAcceptance(""), null);
  assert.equal(parsePendingLegalAcceptance("{"), null);
  assert.equal(parsePendingLegalAcceptance(JSON.stringify({ acceptedAt: "" })), null);
  assert.equal(
    parsePendingLegalAcceptance(JSON.stringify({ acceptedAt: "2026-12-22T18:00:00.000Z" })),
    "2026-12-22T18:00:00.000Z",
  );
});

test("isSignUpContinuationPath is true for Clerk signup sub-routes", () => {
  assert.equal(isSignUpContinuationPath("/sign-up"), false);
  assert.equal(isSignUpContinuationPath("/sign-up/"), false);
  assert.equal(isSignUpContinuationPath("/sign-up/sso-callback"), true);
  assert.equal(isSignUpContinuationPath("/sign-up/verify-email-address"), true);
  assert.equal(isSignUpContinuationPath("/sign-up/continue"), true);
  assert.equal(isSignUpContinuationPath("/sign-up/factor-one"), true);
  assert.equal(isSignUpContinuationPath("/sign-up/factor-two"), true);
  assert.equal(isSignUpContinuationPath("/sign-up/create"), false);
  assert.equal(isSignUpContinuationPath("/sign-in"), false);
});
