# Нормализует текстовые пояснения без изменения технических идентификаторов.
"""Обычная пунктуация для текста. Не применяется к идентификаторам API и примерам."""
import re


def plain_prose(value):
    if not isinstance(value,str):return value
    if not re.search('[\u2014\u2013\u2026\u2192\u2190\u2194\u00b7\u2022\u2027\u2219\u22c5\u30fb\u2713\u2714\u2715\u2716\u26a0\u2605\u2606\u2728\U0001f680\u2705\u274c]',value):return value
    text=value.replace(' \u2014 ',': ').replace('\u2014',': ').replace('\u2013','-').replace('\u2026','...')
    text=text.replace('\u2192',', затем ').replace('\u2190',', из ').replace('\u2194',' / ')
    text=re.sub(r'[^\S\n]*[\u00b7\u2022\u2027\u2219\u22c5\u30fb][^\S\n]*','; ',text)
    text=re.sub('[\u2713\u2714\u2715\u2716\u26a0\u2605\u2606\u2728\U0001f680\u2705\u274c]','',text)
    return re.sub(r'[^\S\n]{2,}',' ',text).strip()


def clean_document_prose(doc):
    for key in ('title','description','api_name'):
        if key in doc:doc[key]=plain_prose(doc[key])
    for endpoint in doc.get('endpoints',[]):
        for key in ('summary','description','contract_description'):
            if key in endpoint:endpoint[key]=plain_prose(endpoint[key])
        for parameter in endpoint.get('parameters',[]):
            if 'description' in parameter:parameter['description']=plain_prose(parameter['description'])
        for response in endpoint.get('response_details',[]):
            if 'description' in response:response['description']=plain_prose(response['description'])
    return doc
