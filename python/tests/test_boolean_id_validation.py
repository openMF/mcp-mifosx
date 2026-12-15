
from unittest.mock import patch

import pytest

from tools.domains.clients import update_client
from tools.domains.loans import delete_loan
from tools.mcp_adapter import fineract_client


@pytest.mark.parametrize("client_id", [True, False])
def test_update_client_rejects_boolean_id(client_id):
    with patch.object(fineract_client, "execute_get") as get, patch.object(
        fineract_client, "execute_put"
    ) as put:
        result = update_client.func(client_id)

    assert "error" in result
    get.assert_not_called()
    put.assert_not_called()


@pytest.mark.parametrize("loan_id", [True, False])
def test_delete_loan_rejects_boolean_id(loan_id):
    with patch.object(fineract_client, "execute_get") as get, patch.object(
        fineract_client, "execute_delete"
    ) as delete:
        result = delete_loan.func(loan_id)

    assert "error" in result
    get.assert_not_called()
    delete.assert_not_called()
