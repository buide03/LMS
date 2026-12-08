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
 * HS256 JSON Web Token helper for local_aitutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor;

use invalid_parameter_exception;
use JsonException;
use moodle_exception;

/**
 * Signs and verifies short-lived HS256 JWT tokens using PHP hash_hmac.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class jwt {
    /** @var int Token lifetime in seconds (5 minutes). */
    public const TTL_SECONDS = 300;

    /**
     * Create and sign an HS256 JWT token for the AI Tutor agent service.
     *
     * @param int $userid Moodle user ID placed in the sub claim.
     * @param int $courseid Moodle course ID.
     * @param int $cmid Moodle course module ID.
     * @param string $role Role identifier in the course context.
     * @param string|null $secret Explicit HMAC secret, or null to read plugin config.
     * @param int|null $now Reference Unix timestamp, or null for current time.
     * @return string Compact JWS token string.
     */
    public static function create_token(
        int $userid,
        int $courseid,
        int $cmid,
        string $role,
        ?string $secret = null,
        ?int $now = null
    ): string {
        if ($userid <= 0) {
            throw new invalid_parameter_exception('Invalid userid for JWT.');
        }
        if ($courseid <= 0) {
            throw new invalid_parameter_exception('Invalid courseid for JWT.');
        }
        if ($cmid < 0) {
            throw new invalid_parameter_exception('Invalid cmid for JWT.');
        }
        if (trim($role) === '') {
            throw new invalid_parameter_exception('Invalid role for JWT.');
        }
        $issuedat = $now ?? time();
        $claims = [
            'sub' => (string) $userid,
            'courseid' => $courseid,
            'cmid' => $cmid,
            'role' => $role,
            'iat' => $issuedat,
            'exp' => $issuedat + self::TTL_SECONDS,
            'jti' => bin2hex(random_bytes(16)),
        ];

        return self::encode($claims, $secret);
    }

    /**
     * Encode an associative array of claims as an HS256 JWT string.
     *
     * @param array $claims Associative array of JWT payload claims.
     * @param string|null $secret Explicit HMAC secret, or null to read plugin config.
     * @return string Signed compact JWT string.
     */
    public static function encode(array $claims, ?string $secret = null): string {
        $resolvedsecret = self::resolve_secret($secret);
        $header = [
            'alg' => 'HS256',
            'typ' => 'JWT',
        ];

        try {
            $headerjson = json_encode($header, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
            $payloadjson = json_encode($claims, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
        } catch (JsonException $exception) {
            throw new invalid_parameter_exception('Failed to encode JWT JSON: ' . $exception->getMessage());
        }

        $encodedheader = self::base64url_encode($headerjson);
        $encodedpayload = self::base64url_encode($payloadjson);
        $signinginput = $encodedheader . '.' . $encodedpayload;
        $signature = hash_hmac('sha256', $signinginput, $resolvedsecret, true);

        return $signinginput . '.' . self::base64url_encode($signature);
    }

    /**
     * Verify an HS256 JWT token signature, structure, required claims, and expiration.
     *
     * @param string $token Compact JWT token string.
     * @param string|null $secret Explicit HMAC secret, or null to read plugin config.
     * @param int|null $now Reference Unix timestamp, or null for current time.
     * @return array Verified associative array of JWT claims.
     */
    public static function verify_token(string $token, ?string $secret = null, ?int $now = null): array {
        $resolvedsecret = self::resolve_secret($secret);
        $parts = explode('.', $token);
        if (count($parts) !== 3 || $parts[0] === '' || $parts[1] === '' || $parts[2] === '') {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        $headerjson = self::base64url_decode($parts[0]);
        $payloadjson = self::base64url_decode($parts[1]);
        $actualsig = self::base64url_decode($parts[2]);

        try {
            $header = json_decode($headerjson, true, 16, JSON_THROW_ON_ERROR);
            $payload = json_decode($payloadjson, true, 16, JSON_THROW_ON_ERROR);
        } catch (JsonException $exception) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        if (!is_array($header) || !is_array($payload)) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }
        if (($header['alg'] ?? null) !== 'HS256' || ($header['typ'] ?? 'JWT') !== 'JWT') {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        $signinginput = $parts[0] . '.' . $parts[1];
        $expectedsig = hash_hmac('sha256', $signinginput, $resolvedsecret, true);
        if (!hash_equals($expectedsig, $actualsig)) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        $currenttime = $now ?? time();
        if (!isset($payload['exp']) || !is_int($payload['exp'])) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }
        if ($payload['exp'] <= $currenttime) {
            throw new moodle_exception('error_jwt_expired', 'local_aitutor');
        }
        if (isset($payload['nbf']) && (!is_int($payload['nbf']) || $payload['nbf'] > $currenttime)) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        $required = ['sub', 'courseid', 'cmid', 'role', 'jti'];
        foreach ($required as $claimkey) {
            if (!array_key_exists($claimkey, $payload) || $payload[$claimkey] === '' || $payload[$claimkey] === null) {
                throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
            }
        }

        return $payload;
    }

    /**
     * Resolve and validate the non-empty HS256 secret.
     *
     * @param string|null $secret Explicit secret or null to load from plugin settings.
     * @return string Non-empty HMAC secret.
     */
    private static function resolve_secret(?string $secret): string {
        if ($secret === null) {
            $configured = get_config('local_aitutor', 'jwt_secret');
            $resolvedsecret = is_string($configured) ? $configured : '';
        } else {
            $resolvedsecret = $secret;
        }

        if ($resolvedsecret === '') {
            throw new moodle_exception('error_missing_jwt_secret', 'local_aitutor');
        }

        return $resolvedsecret;
    }

    /**
     * Encode binary or string data using RFC 7515 Base64URL without padding.
     *
     * @param string $data Raw bytes to encode.
     * @return string Base64URL encoded string.
     */
    private static function base64url_encode(string $data): string {
        return rtrim(strtr(base64_encode($data), '+/', '-_'), '=');
    }

    /**
     * Decode an RFC 7515 Base64URL segment strictly.
     *
     * @param string $data Base64URL string without padding.
     * @return string Decoded raw bytes.
     */
    private static function base64url_decode(string $data): string {
        if ($data === '' || preg_match('/^[A-Za-z0-9\-_]+$/', $data) !== 1) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        $remainder = strlen($data) % 4;
        if ($remainder === 1) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }
        $padded = $data;
        if ($remainder > 0) {
            $padded .= str_repeat('=', 4 - $remainder);
        }

        $decoded = base64_decode(strtr($padded, '-_', '+/'), true);
        if ($decoded === false) {
            throw new moodle_exception('error_invalid_jwt', 'local_aitutor');
        }

        return $decoded;
    }
}
