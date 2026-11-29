import pytest

from test_aws_github_release_iam import (
    GITHUB_ACTIONS_TERRAFORM,
    _assert_single_literal_statement,
    _section,
)


@pytest.mark.parametrize(
    ("addition", "error"),
    [
        ("""
 statement {
   effect = "Allow"
   actions = ["sts:AssumeRoleWithWebIdentity"]
   principals {
     type = "Federated"
     identifiers = [aws_iam_openid_connect_provider.github_actions.arn]
   }
 }
""", "exactly one statement"),
        ("""
  dynamic "statement" {
    for_each = []
    content {
      effect = "Allow"
    }
  }
""", "dynamic"),
        ("\n  source_policy_documents = [data.aws_iam_policy_document.other.json]\n", "source_policy_documents"),
        ("\n  override_policy_documents = [data.aws_iam_policy_document.other.json]\n", "override_policy_documents"),
    ],
    ids=["one-space-indent", "dynamic", "source-policy", "override-policy"],
)
def test_release_trust_rejects_additional_statement_sources(addition, error):
    trust = _section(
        GITHUB_ACTIONS_TERRAFORM.read_text(),
        'data "aws_iam_policy_document" "github_release_assume_role" {',
        '\nresource "aws_iam_role" "github_release"',
    )
    body, close = trust.rsplit("}", maxsplit=1)
    with pytest.raises(AssertionError, match=error):
        _assert_single_literal_statement(body + addition + "}" + close)
