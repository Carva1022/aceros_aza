import csv,matplotlib.pyplot as plt
with open('resultados/date.csv',encoding='utf-8-sig') as f:
 rows=list(csv.DictReader(f,delimiter=';'))
fig,ax=plt.subplots(figsize=(9,3.1))
x=list(range(1,len(rows)+1))
y=[float(r['aprobacion_pct']) for r in rows]
ax.plot(x,y,color='#006866',marker='o',markersize=4)
ax.axvline(35.5,ls='--',color='#b14925')
ax.set(xlabel='Día de simulación',ylabel='Aprobación (%)',ylim=(78,92),xticks=[1,10,20,30,36,40,50,60,70])
ax.grid(axis='y',alpha=.22)
ax.spines[['top','right']].set_visible(False)
ax.text(36,79,'Día 35 con dos versiones',color='#963916')
fig.tight_layout()
fig.savefig('tendencia.png',dpi=190)
