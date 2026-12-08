<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// Moodle is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with Moodle.  If not, see <http://www.gnu.org/licenses/>.

/**
 * Unit tests for the HS256 JWT helper.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

/**
 * Tests for {@see \local_aitutor\jwt}.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 * @covers     \local_aitutor\jwt
 */
final class jwt_test extends \advanced_testcase {
    /** @var string Shared secret used by these tests. */
    private const SECRET = 'unit-test-secret-not-real';

    /**
     * Decode a base64url segment for inspection.
     *
     * @param string $segment Base64url segment.
     * @return array Decoded JSON object.
     */
    private function decode_segment(string $segment): array {
        $padded = str_pad(strtr($segment, '-_', '+/'), (int) (ceil(strlen($segment) / 4) * 4), '=');
        return json_decode(base64_decode($padded), true);
    }

    /**
     * Base64url encode helper for forging tokens.
     *
     * @param string $data Raw data.
     * @return string Encoded string.
     */
    private function b64(string $data): string {
        return rtrim(strtr(base64_encode($data), '+/', '-_'), '=');
    }

    /**
     * A token has the expected header, claims and a 300 second lifetime.
     */
    public function test_create_token_claims(): void {
        $now = 1800000000;
        $token = jwt::create_token(42, 7, 99, 'student', self::SECRET, $now);

        $parts = explode('.', $token);
        $this->assertCount(3, $parts);
        $header = $this->decode_segment($parts[0]);
        $this->assertSame(['alg' => 'HS256', 'typ' => 'JWT'], $header);

        $claims = $this->decode_segment($parts[1]);
        $this->assertSame('42', $claims['sub']);
        $this->assertSame(7, $claims['courseid']);
        $this->assertSame(99, $claims['cmid']);
        $this->assertSame('student', $claims['role']);
        $this->assertSame($now + 300, $claims['exp']);
        $this->assertSame(32, strlen($claims['jti']));
    }

    /**
     * The signature equals an independently computed HMAC-SHA256.
     */
    public function test_signature_matches_hmac(): void {
        $token = jwt::create_token(1, 2, 3, 'teacher', self::SECRET, 1800000000);
        [$h, $p, $s] = explode('.', $token);
        $expected = $this->b64(hash_hmac('sha256', $h . '.' . $p, self::SECRET, true));
        $this->assertSame($expected, $s);
    }

    /**
     * Every token gets a unique jti.
     */
    public function test_jti_is_unique(): void {
        $first = jwt::verify_token(jwt::create_token(1, 2, 3, 'student', self::SECRET), self::SECRET);
        $second = jwt::verify_token(jwt::create_token(1, 2, 3, 'student', self::SECRET), self::SECRET);
        $this->assertNotSame($first['jti'], $second['jti']);
    }

    /**
     * A freshly created token verifies and returns its claims.
     */
    public function test_verify_roundtrip(): void {
        $now = 1800000000;
        $token = jwt::create_token(5, 6, 7, 'student', self::SECRET, $now);
        $claims = jwt::verify_token($token, self::SECRET, $now + 10);
        $this->assertSame('5', $claims['sub']);
        $this->assertSame(6, $claims['courseid']);
        $this->assertSame(7, $claims['cmid']);
        $this->assertSame('student', $claims['role']);
    }

    /**
     * The secret is read from plugin config when not passed explicitly.
     */
    public function test_secret_from_config(): void {
        $this->resetAfterTest();
        set_config('jwt_secret', 'config-secret', 'local_aitutor');
        $token = jwt::create_token(1, 2, 3, 'student');
        $claims = jwt::verify_token($token);
        $this->assertSame('1', $claims['sub']);
        $this->expectException(\moodle_exception::class);
        jwt::verify_token($token, 'another-secret');
    }

    /**
     * A token is accepted just before expiry and rejected at and after expiry.
     */
    public function test_expiry(): void {
        $now = 1800000000;
        $token = jwt::create_token(1, 2, 3, 'student', self::SECRET, $now);
        $claims = jwt::verify_token($token, self::SECRET, $now + 299);
        $this->assertSame($now + 300, $claims['exp']);

        try {
            jwt::verify_token($token, self::SECRET, $now + 300);
            $this->fail('Expired token must be rejected.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_jwt_expired', $e->errorcode);
        }
        try {
            jwt::verify_token($token, self::SECRET, $now + 4000);
            $this->fail('Expired token must be rejected.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_jwt_expired', $e->errorcode);
        }
    }

    /**
     * A wrong secret fails verification.
     */
    public function test_wrong_secret_rejected(): void {
        $token = jwt::create_token(1, 2, 3, 'student', self::SECRET);
        try {
            jwt::verify_token($token, 'wrong-secret');
            $this->fail('Signature mismatch must be rejected.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_invalid_jwt', $e->errorcode);
        }
    }

    /**
     * A tampered payload fails verification.
     */
    public function test_tampered_payload_rejected(): void {
        $token = jwt::create_token(1, 2, 3, 'student', self::SECRET);
        [$h, $p, $s] = explode('.', $token);
        $claims = $this->decode_segment($p);
        $claims['role'] = 'teacher';
        $forged = $h . '.' . $this->b64(json_encode($claims)) . '.' . $s;
        $this->expectException(\moodle_exception::class);
        $this->expectExceptionMessage(get_string('error_invalid_jwt', 'local_aitutor'));
        jwt::verify_token($forged, self::SECRET);
    }

    /**
     * Tokens using alg none or another algorithm are rejected.
     */
    public function test_alg_none_rejected(): void {
        $header = $this->b64(json_encode(['alg' => 'none', 'typ' => 'JWT']));
        $payload = $this->b64(json_encode([
            'sub' => '1', 'courseid' => 2, 'cmid' => 3, 'role' => 'student',
            'exp' => time() + 300, 'jti' => 'abc',
        ]));
        $this->expectException(\moodle_exception::class);
        jwt::verify_token($header . '.' . $payload . '.' . $this->b64('x'), self::SECRET);
    }

    /**
     * Malformed tokens are rejected.
     *
     * @dataProvider malformed_provider
     * @param string $token Malformed token.
     */
    public function test_malformed_rejected(string $token): void {
        $this->expectException(\moodle_exception::class);
        jwt::verify_token($token, self::SECRET);
    }

    /**
     * Malformed token examples.
     *
     * @return array Test cases.
     */
    public static function malformed_provider(): array {
        return [
            'empty' => [''],
            'two parts' => ['a.b'],
            'four parts' => ['a.b.c.d'],
            'empty segment' => ['a..c'],
            'bad characters' => ['a$.b$.c$'],
        ];
    }

    /**
     * A correctly signed token with a missing required claim is rejected.
     */
    public function test_missing_claim_rejected(): void {
        $token = jwt::encode([
            'sub' => '1', 'courseid' => 2, 'cmid' => 3, 'role' => 'student',
            'exp' => time() + 300,
        ], self::SECRET);
        $this->expectException(\moodle_exception::class);
        jwt::verify_token($token, self::SECRET);
    }

    /**
     * An unconfigured secret is an error rather than an empty-key signature.
     */
    public function test_missing_secret(): void {
        $this->resetAfterTest();
        unset_config('jwt_secret', 'local_aitutor');
        try {
            jwt::create_token(1, 2, 3, 'student');
            $this->fail('A missing secret must be an error.');
        } catch (\moodle_exception $e) {
            $this->assertSame('error_missing_jwt_secret', $e->errorcode);
        }
    }

    /**
     * Invalid input arguments are rejected.
     *
     * @dataProvider invalid_args_provider
     * @param int $userid User id.
     * @param int $courseid Course id.
     * @param int $cmid Course module id.
     * @param string $role Role.
     */
    public function test_invalid_arguments(int $userid, int $courseid, int $cmid, string $role): void {
        $this->expectException(\invalid_parameter_exception::class);
        jwt::create_token($userid, $courseid, $cmid, $role, self::SECRET);
    }

    /**
     * Invalid argument combinations.
     *
     * @return array Test cases.
     */
    public static function invalid_args_provider(): array {
        return [
            'user' => [0, 2, 3, 'student'],
            'course' => [1, 0, 3, 'student'],
            'cmid' => [1, 2, -1, 'student'],
            'role' => [1, 2, 3, ' '],
        ];
    }
}
