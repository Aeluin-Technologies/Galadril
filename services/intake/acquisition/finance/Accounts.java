package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.regex.Pattern;

/** Envelope contracts for one page of read-only account information. */
final class Accounts {
    private static final Pattern CURRENCY = Pattern.compile("[A-Z]{3}");

    static boolean openBanking(JsonNode root) {
        var rows = root.path("Data").path("Account");
        if (!rows.isArray()) {
            return false;
        }
        for (var account : rows) {
            var id = account.path("AccountId");
            var currency = account.path("Currency");
            if (!id.isTextual() || id.textValue().isBlank() || !currency.isTextual()
                    || !CURRENCY.matcher(currency.textValue()).matches()) {
                return false;
            }
        }
        return true;
    }

    static boolean powens(JsonNode root) {
        var rows = root.path("accounts");
        if (!rows.isArray()) {
            return false;
        }
        for (var account : rows) {
            if (!positiveId(account.path("id")) || !positiveId(account.path("id_connection"))) {
                return false;
            }
        }
        return true;
    }

    private static boolean positiveId(JsonNode id) {
        return id.isIntegralNumber() && id.canConvertToLong() && id.longValue() > 0;
    }
}
