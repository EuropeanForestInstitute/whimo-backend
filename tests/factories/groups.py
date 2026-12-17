import factory
import pytest

from tests.factories.base import BaseFactory
from whimo.db.enums.groups import GroupMemberRole, GroupMemberStatus
from whimo.db.models import Group, GroupMember


class GroupFactory(BaseFactory[Group]):
    class Meta:
        model = Group

    code = factory.Sequence(lambda n: f"CODE{n:04d}")
    account = factory.SubFactory("tests.factories.users.UserFactory", with_gadgets=False, is_group=True)


class GroupMemberFactory(BaseFactory[GroupMember]):
    class Meta:
        model = GroupMember

    group = factory.SubFactory(GroupFactory)
    user = factory.SubFactory("tests.factories.users.UserFactory")
    name = factory.Faker("name")
    role = GroupMemberRole.MEMBER
    status = GroupMemberStatus.ACTIVE
    joined_at = None
    join_seen_at = factory.SelfAttribute("joined_at")


@pytest.fixture(autouse=True)
def reset_groups_factories() -> None:
    GroupFactory.reset_sequence()
    GroupMemberFactory.reset_sequence()
