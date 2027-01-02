// SPDX-License-Identifier: BSD-3-Clause
namespace {
const char *indexOption = std::getenv("VMT_TLB_INDEX");
const bool indexFold = indexOption && std::string(indexOption)!="low";
const bool indexAsid = indexOption && std::string(indexOption)=="asid";

TLBTypes::KeyType
indexOnly(TLBTypes::KeyType key,unsigned salt)
{
    const auto vpn=key.va >> key.pageSize;
    key.va=Addr(foldVpn(vpn)^salt) << key.pageSize;
    return key;
}
}
