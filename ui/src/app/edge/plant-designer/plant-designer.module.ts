import { NgModule } from "@angular/core";
import { RouterModule, Routes } from "@angular/router";
import { PlantCanvasComponent } from "./components/canvas/plant-canvas.component";

const routes: Routes = [
    {
        path: "",
        component: PlantCanvasComponent,
    },
];

@NgModule({
    imports: [PlantCanvasComponent, RouterModule.forChild(routes)],
})
export class PlantDesignerModule {}
