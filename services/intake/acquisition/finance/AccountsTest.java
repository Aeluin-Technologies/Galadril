package galadril.acquisition;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;

/** Independent malformed-row controls and deterministic account identity boundaries. */
public final class AccountsTest {
    public static void main(String[] args) {
        var nodes = JsonNodeFactory.instance;
        var uk = nodes.objectNode();
        var rows = uk.putObject("Data").putArray("Account");
        rows.addObject().put("AccountId", "sample").put("Currency", "EUR");
        expect(Accounts.openBanking(uk));
        expect(!Accounts.powens(uk));
        rows.addObject().put("AccountId", "other").put("Currency", "eur");
        expect(!Accounts.openBanking(uk));

        var powens = nodes.objectNode();
        var accounts = powens.putArray("accounts");
        var item = accounts.addObject().put("id_connection", 1);
        for (int id = -64; id <= 64; id++) {
            item.put("id", id);
            expect(Accounts.powens(powens) == (id > 0));
            item.put("id", Integer.toString(id));
            expect(!Accounts.powens(powens));
        }
        item.put("id", 1).put("id_connection", 0);
        expect(!Accounts.powens(powens));
        expect(!Accounts.openBanking(powens));
    }

    private static void expect(boolean accepted) {
        if (!accepted) {
            throw new AssertionError("incorrect account validation");
        }
    }
}
